import json
from pathlib import Path
from subprocess import CompletedProcess, DEVNULL

import pytest

from research_multiplier.model_adapters import AdapterReply
from research_multiplier.models import cli_executor, connections, local_ollama
from research_multiplier.models.connection_secrets import CredentialStoreError
from research_multiplier.models.model_errors import ModelFailure


pytestmark = pytest.mark.offline


class Secrets:
    def __init__(self):
        self.values = {}

    def add(self, identifier, value):
        self.values[identifier] = value

    def get(self, identifier):
        return self.values.get(identifier)

    def remove(self, identifier):
        self.values.pop(identifier, None)


def test_added_connections_are_the_only_saved_profiles_and_keys_stay_separate(tmp_path):
    location = tmp_path / "settings" / "connections.sqlite3"
    secrets = Secrets()
    registry = connections.Registry(location, secrets=secrets)
    assert registry.list() == []
    assert not location.exists()

    request = {"provider": "anthropic", "model": "test-claude", "label": "Work", "api_key": "test-secret-api-key"}
    added = registry.add(request)
    saved = connections.Registry(location, secrets=secrets)
    assert saved.list() == [added]
    assert added["status"] == "untested"
    assert secrets.get(added["id"]) == request["api_key"]
    assert request["api_key"].encode() not in location.read_bytes()
    config, identity = saved.resolve(added["id"])
    assert config.api_key == request["api_key"]
    assert config.base_url == "https://api.anthropic.com/v1"
    assert identity == saved.identity(added["id"])
    assert identity["fingerprint"] == added["fingerprint"]
    assert not ({"api_key", "binary", "label"} & identity.keys())

    with registry.use(added["id"]):
        with pytest.raises(connections.ConnectionError, match=r"connection\.busy"):
            saved.remove(added["id"])
    saved.remove(added["id"])
    saved.remove(added["id"])
    assert not registry.list() and not secrets.values
    with pytest.raises(connections.ConnectionError, match=r"connection\.missing"):
        registry.config(added["id"])
    replacement = registry.add(request)
    assert replacement["id"] != added["id"]
    assert replacement["fingerprint"] != added["fingerprint"]


def test_local_connection_is_private_and_rechecks_its_exact_selector(tmp_path, monkeypatch):
    registry = connections.Registry(tmp_path / "connections.sqlite3", secrets=Secrets())
    probe = {"capabilities": ["completion"], "details": {"family": "fixture"}}
    calls = []

    def show(endpoint, request, headers, timeout, *, use_proxy):
        calls.append((endpoint, request))
        assert not headers and not use_proxy and timeout <= 2
        return probe

    monkeypatch.setattr(local_ollama, "post_json", show)
    document = {"provider": "ollama-native", "model": "fixture:latest"}
    connection = registry.add(document)
    assert connection["model"] == "fixture:latest:local"
    assert registry.add(document) == connection
    assert not calls
    with registry.use(connection["id"]) as (config, identity):
        assert config.private and config.api_key is None and config.binary is None
        assert config.model == identity["model"] == connection["model"]
        assert identity == registry.identity(connection["id"])
    assert calls == [(f"{local_ollama.URL}/api/show", {"model": "fixture:latest:local"})]

    probe["remote_host"] = "external.invalid"
    with pytest.raises(connections.ConnectionError, match=r"connection\.model_unavailable"):
        registry.resolve(connection["id"])
    for fields in ({"api_key": "synthetic"}, {"model": "model:cloud"}, {"model": "model:local"}):
        with pytest.raises(connections.ConnectionError, match=r"connection\.invalid"):
            registry.add(document | fields)

    registry.remove(connection["id"])
    assert registry.list() == []


def test_macos_registry_uses_trellin_settings_and_preserves_an_earlier_registry(tmp_path, monkeypatch):
    app_home = tmp_path / "Trellin"
    legacy_config = tmp_path / "config"
    secrets = Secrets()
    monkeypatch.setattr(connections.sys, "platform", "darwin")
    monkeypatch.setenv("RM_TRELLIN_HOME", str(app_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(legacy_config))
    preferred = app_home / "Settings" / "model-connections.sqlite3"
    legacy_path = legacy_config / "research-multiplier" / preferred.name
    assert connections.Registry(secrets=secrets).list() == []
    assert not preferred.exists() and not legacy_path.exists()
    fields = {"provider": "anthropic", "model": "fixture", "api_key": "test-secret"}
    legacy = connections.Registry(legacy_path, secrets=secrets).add(fields)
    assert connections.Registry(secrets=secrets).list() == [legacy]
    current = connections.Registry(preferred, secrets=secrets).add(fields)
    assert connections.Registry(secrets=secrets).list() == [current]


def test_keychain_failure_rolls_back_saved_descriptor(tmp_path):
    class Unavailable(Secrets):
        def add(self, identifier, value):
            raise CredentialStoreError("Secret details are not safe to show.")

    registry = connections.Registry(tmp_path / "connections.sqlite3", secrets=Unavailable())
    with pytest.raises(connections.ConnectionError, match=r"^connection\.keychain_unavailable$"):
        registry.add({"provider": "openai", "model": "test-gpt", "api_key": "test-failed-secret"})
    assert registry.list() == []


@pytest.mark.parametrize("provider,command", [("codex-cli", "codex"), ("claude-code", "claude")])
def test_native_binary_is_part_of_the_authorized_identity(provider, command, tmp_path, monkeypatch):
    binary = tmp_path / command
    monkeypatch.setattr(connections.shutil, "which", lambda value, **kwargs: str(binary) if binary.exists() else None)
    registry = connections.Registry(tmp_path / "connections.sqlite3")
    row = registry.add({"provider": provider, "model": "test-model", "binary": str(binary)})
    assert row["fingerprint"] is None
    assert row["status"] == "connection.missing_cli"

    binary.write_text("first executable")
    binary.chmod(0o700)
    before = registry.identity(row["id"])
    assert before["fingerprint"] == registry.list()[0]["fingerprint"]
    replacement = tmp_path / "replacement"
    replacement.write_text("different binary")
    replacement.chmod(0o700)
    replacement.replace(binary)
    assert registry.identity(row["id"])["fingerprint"] != before["fingerprint"]


def test_native_discovery_checks_sign_in_and_registers_only_the_selected_tool(tmp_path, monkeypatch):
    location = tmp_path / "connections.sqlite3"
    codex = tmp_path / "codex"
    codex.write_text("fixture")
    codex.chmod(0o700)
    registry = connections.Registry(location, secrets=Secrets())

    def find_binary(provider, selected):
        if provider == "codex-cli" and selected in {None, str(codex)}:
            return str(codex)

    login = []
    sign_in_allowed = True

    def check_login(provider, binary):
        login.append((provider, binary))
        if not sign_in_allowed:
            raise ModelFailure("authentication", "private native output")

    def unexpected(*args, **kwargs):
        pytest.fail("Discovery and registration must not run inference.")

    monkeypatch.setattr(connections, "_binary", find_binary)
    monkeypatch.setattr(cli_executor, "require_native_login", check_login)
    monkeypatch.setattr(cli_executor, "codex_models", lambda binary: [
        {"slug": "fixture-codex", "display_name": "Fixture Codex"},
        {"slug": "bad model", "display_name": "Invalid"},
        {"slug": "fixture-codex", "display_name": "Duplicate"},
    ])
    monkeypatch.setattr(connections, "_adapter", unexpected)
    assert registry.native() == [{"provider": "codex-cli", "status": "signed_in",
                                  "models": [{"id": "fixture-codex", "label": "Fixture Codex"}]}]
    assert registry.list() == [] and not location.exists()
    assert login == [("codex-cli", str(codex))]

    for invalid in ({"provider": "openai"}, {"provider": "codex-cli", "binary": "/user/path"},
                    {"provider": "codex-cli", "model": "--invalid"}, {"provider": "codex-cli", "api_key": "secret"}):
        with pytest.raises(connections.ConnectionError, match=r"^connection\.invalid$"):
            registry.add_native(invalid)
    with pytest.raises(connections.ConnectionError, match=r"^connection\.missing_cli$"):
        registry.add_native({"provider": "claude-code"})
    assert len(login) == 1 and not location.exists()

    sign_in_allowed = False
    assert registry.native() == [{"provider": "codex-cli", "status": "connection.authentication", "models": []}]
    with pytest.raises(connections.ConnectionError, match=r"^connection\.authentication$"):
        registry.add_native({"provider": "codex-cli"})
    assert not location.exists()

    sign_in_allowed = True
    selected = registry.add_native({"provider": "codex-cli"})
    assert selected["provider"] == "codex-cli" and selected["model"] == "native-default"
    assert selected["status"] == "untested" and selected["label"] == "Codex"
    assert set(selected) == {"id", "provider", "model", "status", "label", "fingerprint"}
    assert registry.add_native({"provider": "codex-cli"}) == selected
    assert registry.list() == [selected]
    explicit = registry.add_native({"provider": "codex-cli", "model": "fixture-codex"})
    assert registry.add_native({"provider": "codex-cli", "model": "fixture-codex"}) == explicit
    assert explicit["model"] == "fixture-codex" and explicit["fingerprint"] != selected["fingerprint"]
    assert registry.config(explicit["id"]).model == "fixture-codex"
    assert registry.config(selected["id"]).model == "native-default"
    assert not registry._secrets.values

    class Adapter:
        def complete(self, request):
            assert request["model_id"] == "fixture-codex"
            return AdapterReply("fixture", "fixture-codex", model_id_reported=did_report)

    monkeypatch.setattr(connections, "_adapter", lambda *args: Adapter())
    for did_report in (True, False):
        result = registry.test(explicit["id"])
        assert result == {"status": "connected", "provider": "codex-cli", "model": "fixture-codex",
                          "reported_model": "fixture-codex" if did_report else None}


def test_codex_catalog_uses_native_metadata_without_project_material(monkeypatch):
    monkeypatch.setenv("RM_HUMAN_DSN", "private")
    monkeypatch.setenv("OPENAI_API_KEY", "private")

    def run(command, *, cwd, env, timeout, stdin, stdout, stderr, check):
        assert command == ["/path/to/codex", "debug", "models"]
        assert list(Path(cwd).iterdir()) == []
        assert not {"RM_HUMAN_DSN", "OPENAI_API_KEY"} & env.keys()
        assert timeout == 6 and stdin == stderr == DEVNULL and not check
        return CompletedProcess(command, 0, b'''{"models": [
            {"slug":"test","visibility":"list","display_name":"Test"},
            {"slug":"hidden","visibility":"hide"}]}''', b"")

    monkeypatch.setattr(cli_executor.subprocess, "run", run)
    assert cli_executor.codex_models("/path/to/codex") == [
        {"slug": "test", "visibility": "list", "display_name": "Test"},
    ]
    monkeypatch.setattr(cli_executor.subprocess, "run", lambda *a, **k: CompletedProcess([], 0, b"bad", b""))
    assert cli_executor.codex_models("/path/to/codex") == []


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_connection_test_is_synthetic_and_sanitizes_failure(provider, tmp_path, monkeypatch):
    probe_calls = []
    outcome = [AdapterReply("reachable", "model-from-provider")]

    class Adapter:
        def complete(self, request):
            probe_calls.append(request)
            if isinstance(outcome[0], ModelFailure):
                raise outcome[0]
            return outcome[0]

    def get_adapter(config, timeout, post):
        assert config.provider == provider and config.api_key == "fake-key"
        assert timeout == 45 and callable(post)
        return Adapter()

    monkeypatch.setattr(connections, "_adapter", get_adapter)
    registry = connections.Registry(tmp_path / "connections.sqlite3", secrets=Secrets())
    row = registry.add({"provider": provider, "model": "test-model", "api_key": "fake-key"})
    assert not probe_calls
    assert registry.test(row["id"]) == {"status": "connected", "provider": provider, "model": "test-model"}
    assert len(probe_calls) == 1
    assert probe_calls[0]["messages"] == [
        {"role": "system", "content": 'Return exactly the JSON object {"reachable":true}.'},
        {"role": "user", "content": "{}"},
    ]
    assert probe_calls[0]["budget"] == {"wall_seconds": 45, "max_attempts": 1, "max_model_calls": 1,
                                       "max_tokens": 256}
    outcome[0] = ModelFailure("authentication", "Provider body with fake-key")
    assert registry.test(row["id"])["status"] == "connection.authentication"
    assert registry.list()[0]["status"] == "connection.authentication"
    assert "fake-key" not in repr(registry.list())


@pytest.mark.parametrize("provider,command", [("codex-cli", ("login", "status")), ("claude-code", ("auth", "status"))])
def test_native_login_check_never_receives_project_credentials(provider, command, monkeypatch):
    monkeypatch.setenv("RM_HUMAN_DSN", "TEST")
    monkeypatch.setenv("OPENAI_API_KEY", "TEST")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST")

    def run(arguments, *, cwd, env, timeout, stdin, stdout, stderr, check):
        assert arguments == ["/path/to/command", *command]
        assert Path(cwd).name.startswith("rm-proof-worker-")
        assert not any(key in env for key in ["RM_HUMAN_DSN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"])
        assert timeout == 5 and stdin == stdout == stderr == DEVNULL and not check
        return CompletedProcess(arguments, 1)

    monkeypatch.setattr(cli_executor.subprocess, "run", run)
    with pytest.raises(ModelFailure, match="Complete sign-in") as failure:
        cli_executor.require_native_login(provider, "/path/to/command")
    assert failure.value.code == "authentication"


@pytest.mark.parametrize("provider,signal,code", [
    ("codex-cli", 'provider HTTP 400 {"code":"model_not_found"}', "model_unavailable"),
    ("claude-code", "There's an issue with the selected model (claude-fixture). "
                    "It may not exist or you may not have access to it. Run /model to pick a different model.",
     "model_unavailable"),
    ("claude-code", "Too many requests. Usage limit.", "rate_limit"),
    ("claude-code", "Network error: connection refused", "transport"),
])
def test_native_failures_show_actionable_codes_without_process_output(provider, signal, code, monkeypatch):
    outcomes = iter([CompletedProcess([], 0, "test version\n", ""),
                     CompletedProcess([], 1, signal + " DO NOT SHOW THIS", "")])
    monkeypatch.setattr(cli_executor.subprocess, "run", lambda *args, **kw: next(outcomes))
    with pytest.raises(ModelFailure) as failure:
        cli_executor.complete(provider, "/path/to/cli", "test-model", [], 10)
    assert failure.value.code == code
    assert "DO NOT SHOW THIS" not in str(failure.value)


@pytest.mark.parametrize("provider", ["codex-cli", "claude-code"])
def test_native_default_leaves_model_selection_to_the_registered_cli(provider, monkeypatch):
    commands = []
    guard_calls = []
    environments = []

    def isolate(command, environment):
        guard_calls.append(command)
        return command

    def run(command, **options):
        if command[-1] == "--version":
            return CompletedProcess(command, 0, "fixture version", "")
        commands.append(command)
        environments.append((options["env"], options["cwd"]))
        reported = "selected-model" if "selected-model" in command else "actual-model"
        if provider == "codex-cli":
            response = "\n".join(map(json.dumps, [
                {"type": "item.completed", "item": {"type": "agent_message", "text": "fixture"}},
                {"type": "turn.completed", "model": reported, "usage": {}},
            ]))
        else:
            response = json.dumps({"subtype": "success", "result": "fixture", "modelUsage": {reported: {}}})
        return CompletedProcess(command, 0, response, "")

    monkeypatch.setattr(cli_executor, "_isolated_codex_command", isolate)
    monkeypatch.setattr(cli_executor, "_isolated_claude_command", lambda command, env, _: isolate(command, env))
    monkeypatch.setattr(cli_executor.subprocess, "run", run)
    with cli_executor.workbench_connection(provider):
        reply = cli_executor.complete(provider, "/fixture/native", cli_executor.NATIVE_DEFAULT_MODEL, [], 10)
        cli_executor.complete(provider, "/fixture/native", "selected-model", [], 10)
    cli_executor.complete(provider, "/fixture/native", cli_executor.NATIVE_DEFAULT_MODEL, [], 10)

    native, explicitly_selected, legacy = commands
    assert "--model" not in native
    assert explicitly_selected[explicitly_selected.index("--model") + 1] == "selected-model"
    assert legacy[legacy.index("--model") + 1] == cli_executor.NATIVE_DEFAULT_MODEL
    assert reply["model"] == "actual-model" and reply["model_id_reported"]
    assert guard_calls == [native, explicitly_selected]
    for environment, directory in environments[:2]:
        if provider == "claude-code":
            assert environment["CLAUDE_CODE_TMPDIR"] == environment["TMPDIR"] == directory
        else:
            assert "CLAUDE_CODE_TMPDIR" not in environment
    assert "CLAUDE_CODE_TMPDIR" not in environments[2][0]


@pytest.mark.parametrize("provider,selected,reported,match", [
    ("claude-code", "opus", "claude-opus-fixture", True),
    ("claude-code", "opus", "claude-sonnet-fixture", False),
    ("claude-code", "claude-opus-previous", "claude-opus-fixture", False),
    ("codex-cli", "gpt-fixture", "gpt-substitute", False),
    ("codex-cli", "gpt-fixture", None, True),
])
def test_registered_explicit_native_model_checks_reported_identity(provider, selected, reported, match, monkeypatch):
    if provider == "codex-cli":
        response = "\n".join(map(json.dumps, [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "fixture"}},
            {"type": "turn.completed", "model": reported, "usage": {}},
        ]))
    else:
        response = json.dumps({"subtype": "success", "result": "fixture", "modelUsage": {reported: {}}})
    results = iter([CompletedProcess([], 0, "fixture version", ""), CompletedProcess([], 0, response, "")])
    monkeypatch.setattr(cli_executor, "_isolated_codex_command", lambda command, _: command)
    monkeypatch.setattr(cli_executor, "_isolated_claude_command", lambda command, *_: command)
    monkeypatch.setattr(cli_executor.subprocess, "run", lambda *args, **kwargs: next(results))
    with cli_executor.workbench_connection(provider):
        if match:
            reply = cli_executor.complete(provider, "/fixture/native", selected, [], 10)
            assert reply["model"] == (reported or selected)
            assert reply["model_id_reported"] is (reported is not None)
        else:
            with pytest.raises(ModelFailure, match="used a different model") as error:
                cli_executor.complete(provider, "/fixture/native", selected, [], 10)
            assert error.value.code == "model_unavailable"


def test_registered_claude_confines_user_files_and_the_selected_workspace(tmp_path, monkeypatch):
    from research_multiplier.storage import paths

    home = tmp_path / "home"
    workspace = tmp_path / "public case" / "Trellin"
    config = home / "claude-settings"
    launch = tmp_path / "scratch"
    binary = tmp_path / "claude"
    monkeypatch.setattr(cli_executor.Path, "home", lambda: home)
    monkeypatch.setattr(cli_executor.sys, "platform", "darwin")
    monkeypatch.setattr(cli_executor.os, "access", lambda *args: True)
    monkeypatch.setattr(paths, "active_workspace", lambda: workspace)
    guarded = cli_executor._isolated_claude_command(
        [str(binary), "--safe-mode"], {"CLAUDE_CONFIG_DIR": str(config)}, launch,
    )
    assert guarded[:2] == ["/usr/bin/sandbox-exec", "-p"]
    assert guarded[-2:] == [str(binary), "--safe-mode"]
    rule = guarded[2]
    assert f"(subpath {json.dumps(str(home.resolve()))})" in rule.split("(allow file-read-data", 1)[0]
    assert f"(subpath {json.dumps(str(launch.resolve()))})" in rule
    assert f"(literal {json.dumps(str((config / '.credentials.json').resolve()))})" in rule
    assert f'(deny file-read* file-write* (subpath {json.dumps(str(workspace.parent.resolve()))})' in rule


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_registered_codex_dispatch_stops_without_os_isolation(platform, monkeypatch):
    monkeypatch.setattr(cli_executor.sys, "platform", platform)
    monkeypatch.setattr(cli_executor.os, "access", lambda *args: False)
    monkeypatch.setattr(cli_executor.subprocess, "run", lambda *args, **kwargs: pytest.fail("unisolated dispatch"))
    with cli_executor.workbench_connection("codex-cli"):
        with pytest.raises(ModelFailure, match="macOS sandbox") as failure:
            cli_executor.complete("codex-cli", "/path/to/codex", "test-model", [], 10)
    assert failure.value.code == "configuration"


def test_registered_codex_blocks_global_instructions_and_skills_only_for_dispatch(tmp_path, monkeypatch):
    home = tmp_path / "user home"
    codex_home = tmp_path / 'custom "Codex" home'
    home.mkdir()
    codex_home.mkdir()
    linked = tmp_path / "linked user instructions.md"
    linked.write_text("Synthetic global instructions")
    (codex_home / "AGENTS.md").symlink_to(linked)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(cli_executor.Path, "home", lambda: home)
    monkeypatch.setattr(cli_executor.sys, "platform", "darwin")
    monkeypatch.setattr(cli_executor.os, "access", lambda *args: True)

    commands = []

    def run(arguments, **options):
        commands.append(arguments)
        assert options["env"]["CODEX_HOME"] == str(codex_home)
        if arguments[-1] == "--version":
            return CompletedProcess(arguments, 0, "fixture version", "")
        return CompletedProcess(arguments, 1, "synthetic failure", "")

    monkeypatch.setattr(cli_executor.subprocess, "run", run)
    messages = [{"role": "user", "content": "Synthetic request"}]
    with cli_executor.workbench_connection("codex-cli"), pytest.raises(ModelFailure):
        cli_executor.complete("codex-cli", "/path/to/codex", "test-model", messages, 10)
    with pytest.raises(ModelFailure):
        cli_executor.complete("codex-cli", "/path/to/codex", "test-model", messages, 10)

    _, guarded, _, legacy = commands
    assert guarded[:2] == ["/usr/bin/sandbox-exec", "-p"]
    assert f"(literal {json.dumps(str(linked.resolve()))})" in guarded[2]
    assert f"(literal {json.dumps(str(codex_home / 'AGENTS.override.md'))})" in guarded[2]
    assert f"(subpath {json.dumps(str(codex_home / 'skills'))})" in guarded[2]
    assert f"(subpath {json.dumps(str(home / '.agents' / 'skills'))})" in guarded[2]
    assert "project_doc_max_bytes=0" in guarded and guarded[-1] == "-"
    assert legacy[0] == "/path/to/codex" and "project_doc_max_bytes=0" not in legacy


@pytest.mark.parametrize("denied_document_notice", [True, False])
def test_registered_codex_accepts_only_the_sandbox_instruction_notice(denied_document_notice, monkeypatch):
    message = (
        "Failed to read global AGENTS.md instructions from `/test/AGENTS.md`: Operation not permitted (os error 1)"
        if denied_document_notice else "An unrelated error"
    )
    output = "\n".join(map(json.dumps, [
        {"type": "item.completed", "item": {"type": "error", "message": message}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": '{"reachable":true}'}},
        {"type": "turn.completed", "usage": {}},
    ]))
    results = iter([CompletedProcess([], 0, "fixture version", ""), CompletedProcess([], 0, output, "")])
    monkeypatch.setattr(cli_executor, "_isolated_codex_command", lambda command, _: command)
    monkeypatch.setattr(cli_executor.subprocess, "run", lambda *args, **kwargs: next(results))
    with cli_executor.workbench_connection("codex-cli"):
        if denied_document_notice:
            reply = cli_executor.complete("codex-cli", "/path/to/codex", "test-model", [], 10)
            assert reply["choices"][0]["message"]["content"] == '{"reachable":true}'
        else:
            with pytest.raises(ModelFailure, match="Codex attempted an external action."):
                cli_executor.complete("codex-cli", "/path/to/codex", "test-model", [], 10)


@pytest.mark.parametrize("status,body,expected", [
    (400, b'{"error":{"code":"model_not_found"}}', "model_unavailable"),
    (404, b'{"error":{"type":"not_found_error"}}', "model_unavailable"),
    (400, b'{"error":{"message":"provider-only details"}}', "request_rejected"),
])
def test_api_model_failures_have_safe_codes(status, body, expected, monkeypatch):
    import io
    from urllib.error import HTTPError
    from research_multiplier.models import model_http

    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, status, "Error details", {}, io.BytesIO(body))

    monkeypatch.setattr(model_http, "build_opener", lambda *args: Opener())
    with pytest.raises(ModelFailure) as failure:
        model_http.post_json("https://api.example.test/v1/messages", {}, {}, 1)
    assert failure.value.code == expected
    assert "provider-only details" not in str(failure.value)


def test_intake_grants_are_per_project_and_end_with_their_connection(tmp_path):
    # #355: a project's standing import permission points at its grant record.
    location = tmp_path / "settings" / "connections.sqlite3"
    registry = connections.Registry(location, secrets=Secrets())
    project, other = "01234567-89ab-cdef-0123-456789abcdef", "01234567-89ab-cdef-0123-456789abcdee"
    assert registry.intake_grants(project) == {}
    added = registry.add({"provider": "anthropic", "model": "test-claude", "label": "Work",
                          "api_key": "test-secret-api-key"})
    with pytest.raises(connections.ConnectionError, match=r"connection\.missing"):
        registry.set_intake_grant(project, other, "{}")
    registry.set_intake_grant(project, added["id"], '{"sha256": "a"}')
    registry.set_intake_grant(project, added["id"], '{"sha256": "b"}')
    saved = connections.Registry(location, secrets=Secrets())
    assert saved.intake_grants(project) == {added["id"]: '{"sha256": "b"}'}
    assert saved.intake_grants(other) == {}
    saved.set_intake_grant(project, added["id"], None)
    assert saved.intake_grants(project) == {}
    saved.set_intake_grant(project, added["id"], '{"sha256": "c"}')
    saved.remove(added["id"])
    assert saved.intake_grants(project) == {}


def test_custom_openai_compatible_loopback_endpoint_connects_and_validates_urls(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            received.append((self.path, body))
            payload = json.dumps({
                "id": "chatcmpl-fixture",
                "model": body.get("model", "local-test-model"),
                "choices": [{"finish_reason": "stop", "message": {"content": '{"reachable":true}'}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        registry = connections.Registry(tmp_path / "connections.sqlite3", secrets=Secrets())
        added = registry.add({
            "provider": "openai-compatible",
            "model": "local-test-model",
            "label": "Local vLLM",
            "base_url": f"http://127.0.0.1:{port}/v1/",
        })
        assert added["provider"] == "openai-compatible"
        assert added["base_url"] == f"http://127.0.0.1:{port}/v1"
        assert added["fingerprint"]

        result = registry.test(added["id"])
        assert result["status"] == "connected"
        assert received and received[0][0] == "/v1/chat/completions"

        # Invalid custom URLs and missing remote keys are rejected safely.
        for bad in (
            {"provider": "openai-compatible", "model": "m", "base_url": "http://api.example.test/v1", "api_key": "k"},
            {"provider": "openai-compatible", "model": "m", "base_url": "https://u:p@api.example.test/v1", "api_key": "k"},
            {"provider": "openai-compatible", "model": "m", "base_url": "https://api.example.test/v1?x=1", "api_key": "k"},
            {"provider": "openai-compatible", "model": "m", "api_key": "k"},
            {"provider": "openai", "model": "m", "base_url": "https://api.example.test/v1", "api_key": "k"},
        ):
            with pytest.raises(connections.ConnectionError, match=r"^connection\.invalid$"):
                registry.add(bad)

        with pytest.raises(connections.ConnectionError, match=r"^connection\.missing_key$"):
            registry.add({"provider": "openai-compatible", "model": "m", "base_url": "https://api.example.test/v1"})
    finally:
        server.shutdown()
        server.server_close()


def test_gemini_deepseek_and_legacy_sqlite_migration(tmp_path):
    import sqlite3

    location = tmp_path / "connections.sqlite3"
    # Create an older pre-#473 table without base_url column.
    with sqlite3.connect(location) as db:
        db.execute(
            "CREATE TABLE model_connections ("
            "id TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL, "
            "label TEXT NOT NULL, binary TEXT, status TEXT NOT NULL DEFAULT 'untested', "
            "test_sequence INTEGER NOT NULL DEFAULT 0)"
        )
        db.execute(
            "INSERT INTO model_connections (id, provider, model, label, binary) "
            "VALUES ('11111111-1111-4111-8111-111111111111', 'openai', 'gpt-test', 'Legacy', NULL)"
        )
    location.chmod(0o600)
    secrets = Secrets()
    registry = connections.Registry(location, secrets=secrets)
    assert registry.list()[0]["label"] == "Legacy"

    gemini = registry.add({
        "provider": "gemini",
        "model": "gemini-2.5-pro",
        "label": "Gemini",
        "api_key": "gemini-secret-key",
    })
    assert gemini["provider"] == "gemini"
    assert gemini["fingerprint"]
    cfg, identity = registry.resolve(gemini["id"])
    assert cfg.provider == "openai-compatible"
    assert cfg.family == "gemini"
    assert cfg.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert cfg.api_key == "gemini-secret-key"
    assert identity["provider"] == "gemini"
    assert b"gemini-secret-key" not in location.read_bytes()

    deepseek = registry.add({
        "provider": "deepseek",
        "model": "deepseek-reasoner",
        "api_key": "deepseek-secret-key",
    })
    ds_cfg, _ = registry.resolve(deepseek["id"])
    assert ds_cfg.provider == "deepseek"
    assert ds_cfg.base_url == "https://api.deepseek.com/v1"
    registry.remove(gemini["id"])
    assert secrets.get(gemini["id"]) is None

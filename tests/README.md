# Tests

Run the automated checks by lane. Test code lives here. Research projects, public
examples and generated test outputs use separate directories.

| Marker | Requirements | Command |
| --- | --- | --- |
| `offline` | Python with the development extras | `python -m pytest -m offline` |
| `postgres` | PostgreSQL with pgvector and the package's PostgreSQL extras | `python -m pytest -m postgres` |
| `lean` | The same PostgreSQL setup and Lean 4.19.0 on PATH | `python -m pytest -m lean` |

For either native lane, provide `RM_TEST_DSN` through a private environment for
an administrator on a dedicated disposable PostgreSQL cluster. The tests create
and drop uniquely named databases. The Lean test also creates temporary
capability logins and generates its Lean Core input in the pytest temporary
directory.

### Reuse a local test instance

On macOS or Linux, use the runner with an installed PostgreSQL and matching
pgvector. Choose a private persistent directory outside the checkout with an
existing parent. The runner initializes it on the first call and reuses it
across worktrees, with one foreground test session at a time.

```sh
python scripts/local_postgres.py --state-dir "$TEST_POSTGRES_STATE" \
  --pg-bin "$POSTGRES_BIN" -- python -m pytest -m postgres
```

The runner verifies its dedicated cluster identity before accepting connections
or stopping a server. It passes only its private socket to the child and clears
inherited project database bindings. The command must use synthetic fixtures
and wait for any processes it starts. Every non-system database and role in
this dedicated cluster is disposable and is cleared before and after a session.
Use this directory exclusively through the runner. A plain test failure keeps
its exit status and still cleans up. When a session is killed, the next call
waits for any surviving test command before recovering the dedicated instance.

To inspect it after a failed start, read `postgres.log` in the state directory.
For a damaged or unverified cluster, keep that directory for diagnosis and
select a new private directory. An unmarked existing instance cannot be adopted.
CI and release regression jobs continue using their own fresh clusters.

For installed-package verification, install the wheel with the `dev` and
`postgres` extras in a clean environment. Change to a temporary directory,
unset `PYTHONPATH`, and run the repository tests by absolute path.

```sh
python -m pytest --import-mode=importlib -p no:cacheprovider \
  -m 'postgres or lean' /path/to/repository/tests
```

The [preserved compatibility suite](compat_validation/PROVENANCE.md) runs through
its own runner. See the [contributor guide](../CONTRIBUTING.md#run-the-compatibility-regressions)
for the complete release checks and optional external test data.

## Evidence list performance baseline

The small PostgreSQL test verifies the synthetic history, HTTP response and
query instrumentation in the normal lane. To measure the existing private
evidence list at 1,000, 10,000 and 100,000 rows, install the wheel and use a
dedicated disposable PostgreSQL cluster as described above. From outside the
checkout, unset `PYTHONPATH` and run:

```sh
RM_WORKBENCH_EVIDENCE_BENCHMARK=1 python -m pytest --import-mode=importlib \
  -p no:cacheprovider -m postgres /path/to/repository/tests/postgres/test_workbench_results_metrics.py
```

Keep the `WORKBENCH_EVIDENCE_METRICS` JSON lines with the wheel's commit and
the test machine's hardware details. Each case seeds two verified graph
claims and adds inconclusive numeric receipts with a deterministic review
mix. One archived claim accounts for one quarter of the receipts. Each
measurement times a serial loopback HTTP request through reading its full body.
Cold samples are the first request to each fresh workbench server. The PostgreSQL
server and OS caches remain shared across samples for that size. Warm samples
follow five requests against the same workbench. Latency uses nearest-rank
percentiles. With 24 cold samples, the reported p99 is the largest observed
value. An HTTP or transport failure emits the size, phase and progress before
stopping that case.

The report records the received body length, projection SQL round trips
(each `Store.query` call in the evidence read), and the same SQL plans with
`EXPLAIN (ANALYZE, BUFFERS)` after timing. Connection setup, role checks and
transaction control run through the normal handler during the timed requests.

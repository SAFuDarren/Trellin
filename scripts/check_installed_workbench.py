# SPDX-License-Identifier: Apache-2.0
"""Load the installed Workbench page and its bundled entry assets over HTTP."""

from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
import sys
from threading import Thread
from urllib.parse import urlsplit


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.preloads = []
        self.stylesheets = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script" and attrs.get("type") == "module" and attrs.get("src"):
            self.scripts.append(attrs["src"])
        elif tag == "link" and attrs.get("href"):
            if attrs.get("rel") == "stylesheet":
                self.stylesheets.append(attrs["href"])
            elif attrs.get("rel") == "modulepreload":
                self.preloads.append(attrs["href"])


def read_asset(connection, path, mime):
    connection.request("GET", path)
    response = connection.getresponse()
    if response.status != 200 or response.headers.get_content_type() != mime:
        raise ValueError(f"The Workbench resource {path} is unavailable as {mime} (HTTP {response.status}).")
    data = response.read()
    if not data:
        raise ValueError(f"The Workbench resource {path} is empty.")
    return data


def check_page(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        page = EntryAssets()
        page.feed(read_asset(connection, "/", "text/html").decode("utf-8"))
        if not page.scripts or not page.stylesheets:
            raise ValueError("The Workbench page must reference its bundled script and stylesheet.")
        javascript = page.scripts + page.preloads
        for assets, mime in ((javascript, "text/javascript"), (page.stylesheets, "text/css")):
            for asset in assets:
                target = urlsplit(asset)
                if target.scheme or target.netloc or not target.path.startswith("/assets/"):
                    raise ValueError("Workbench entry assets must be served from the installed bundle.")
                read_asset(connection, asset, mime)
    finally:
        connection.close()


def main(workspace):
    from research_multiplier.workbench.server import WorkbenchServer

    with WorkbenchServer(workspace) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            check_page(server.server_port)
        finally:
            server.shutdown()
            thread.join()
    print("Installed Workbench page, JavaScript and stylesheet loaded.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

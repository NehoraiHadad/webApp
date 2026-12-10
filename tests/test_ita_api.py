import json
from urllib.parse import parse_qs, urlsplit

import pytest
from requests import Response
from requests.adapters import BaseAdapter

from omegaApp.auth import DCIMTransport
from omegaApp.db import get_db
from omegaApp.modules.dcim_client import DCIMClient
from omegaApp.modules.ita_search import SearchContract


class ITAAdapter(BaseAdapter):
    """Capture fully prepared HTTP requests without reaching the network."""

    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def send(self, request, **kwargs):
        self.requests.append(request)
        status, body = next(self.replies)
        response = Response()
        response.status_code = status
        response.request = request
        response.url = request.url
        response._content = b"" if body is None else json.dumps(body).encode()
        return response

    def close(self):
        pass


def install_ita(app, replies, spec=None):
    service = DCIMTransport(
        {
            "DCIM_BASE_URL": "https://ita.invalid/",
            "DCIM_USER": "service",
            "DCIM_PASSWORD": "fixture",
            "DCIM_OPENAPI_FILE": spec,
        }
    )
    adapter = ITAAdapter([(200, {"token": "fixture-token"}), *replies])
    service.session().mount("https://ita.invalid/", adapter)
    app.extensions["dcim_transport"] = service
    return adapter


def test_current_api_and_wire_format(app, client):
    api = install_ita(app, [(200, {"assets": [{"id": "s/1"}]}), (204, None)])
    result = app.test_cli_runner().invoke(args=["dcim-check"])
    assert result.exit_code == 0 and "/api/current/docs/index.html" in result.output
    with app.app_context():
        assert DCIMClient().update_asset("s/1", {"custom/name": "new"}) == {}
    auth, search, patch = api.requests
    assert auth.url == "https://ita.invalid/api/current/authentication"
    assert json.loads(auth.body) == {"userName": "service", "password": "fixture"}
    assert parse_qs(urlsplit(search.url).query) == {
        "q": ["*"],
        "type": ["server"],
        "returnItemLimit": ["1"],
    }
    assert patch.method == "PATCH" and "/assets/s%2F1?" in patch.url
    assert patch.headers["Authorization"].lower() == "bearer fixture-token"
    assert json.loads(patch.body) == [
        {"op": "add", "path": "/custom~1name", "value": "new"}
    ]
    assert DCIMTransport(
        {"DCIM_BASE_URL": "https://ita.invalid/api/v8.1/"}
    ).base.endswith("/api/v8.1")


@pytest.fixture
def spec(tmp_path):
    file = tmp_path / "ita.json"
    file.write_text(
        json.dumps(
            {
                "openapi": "3.0.3",
                "components": {
                    "parameters": {
                        "cap": {
                            "name": "returnItemsLimit",
                            "in": "query",
                            "schema": {"type": "integer", "maximum": 3},
                        }
                    }
                },
                "paths": {
                    "/assets/search": {
                        "parameters": [{"$ref": "#/components/parameters/cap"}],
                        "get": {"parameters": [{"name": "offset", "in": "query"}]},
                    }
                },
            }
        )
    )
    return file


def test_documented_paging_reads_short_pages_until_empty(app, spec):
    api = install_ita(
        app, [(200, [{"id": "a"}]), (200, [{"id": "b"}]), (200, [])], spec
    )
    with app.app_context():
        assert [r["id"] for r in DCIMClient().iter_assets("server")] == ["a", "b"]
    params = [parse_qs(urlsplit(r.url).query) for r in api.requests[1:]]
    assert [p["offset"] for p in params] == [["0"], ["1"], ["2"]]
    assert all(p["returnItemsLimit"] == ["3"] for p in params)


@pytest.mark.parametrize("last", [[{"id": "a"}], {"items": [], "total": 2}])
def test_incomplete_paging_rejected(app, spec, last):
    install_ita(app, [(200, [{"id": "a"}]), (200, last)], spec)
    with app.app_context(), pytest.raises(ValueError):
        list(DCIMClient().iter_assets("server"))


def test_partial_panel_inventory_preserves_missing_assets(app, client):
    install_ita(app, [(200, [])])
    with app.app_context(), get_db() as db:
        db.execute("INSERT INTO panels(dcim_id,status) VALUES ('previous','True')")
    response = client.post("/panels/admin/pullallpanels")
    assert response.status_code == 200 and response.json["reconciled"] is False
    with app.app_context():
        assert get_db().execute("SELECT status FROM panels").fetchone()[0] == "True"


def test_unsupported_contract_fails_at_configuration(tmp_path):
    file = tmp_path / "spec.json"
    file.write_text('{"paths":{"/assets/search":{"get":{}}}}')
    with pytest.raises(ValueError, match="search limit"):
        SearchContract.load(file)


def test_asset_aliases_and_identity(app):
    from omegaApp.modules.dcim_analyzer import DCIMAnalyzer

    row = {"id": "a", "serialNumber": "123", "modelName": "sample", "name": "demo"}
    install_ita(app, [(200, [row]), (200, row)])
    with app.app_context():
        result = DCIMAnalyzer(DCIMClient()).analyze_server(
            {"serial": "123", "hostname": "demo", "model": "sample"}
        )
    assert result["status"] == "found_match"


def test_last_page_cannot_hide_earlier_reported_total(app, spec):
    install_ita(app, [(200, {"items": [{"id": "a"}], "total": 2}), (200, [])], spec)
    with app.app_context(), pytest.raises(ValueError, match="reported total"):
        list(DCIMClient().iter_assets("server"))

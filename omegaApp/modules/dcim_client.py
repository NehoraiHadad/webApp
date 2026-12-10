import click
import requests
from flask.cli import with_appcontext

from ..auth import transport


class AmbiguousAsset(ValueError):
    def __init__(self, rows):
        super().__init__("Select an IT Advisor asset by its identifier")
        self.candidates = [
            {"id": row["id"], "name": row.get("name") or ""} for row in rows[:10]
        ]


class DCIMClient:
    def search_asset(self, search_params, include_details=True):
        params = dict(search_params)
        limit = params.pop("limit", 100)
        rows, total = self._search_page(params, limit)
        if len(rows) > 1 or (total is not None and total > 1):
            raise AmbiguousAsset(rows)
        if rows and total is None:
            contract = transport().search_contract
            if contract.offset:
                more, _ = self._search_page(params, limit, offset=1)
                if more:
                    raise AmbiguousAsset(rows + more)
            elif min(limit, contract.maximum or limit) == 1:
                raise AmbiguousAsset(rows)
        if not rows:
            return None
        return self.get_asset_details(rows[0]["id"]) if include_details else rows[0]

    def _search_page(self, criteria, limit, offset=0):
        service = transport()
        contract = service.search_contract
        if type(limit) is not int or limit < 1:
            raise ValueError("Invalid IT Advisor search limit")
        params = {
            **criteria,
            "q": criteria.get("q") or "*",
            contract.limit: min(limit, contract.maximum or limit),
        }
        if contract.offset:
            params[contract.offset] = offset
        elif offset:
            raise ValueError(
                "The selected IT Advisor API does not declare offset pagination"
            )
        if service.contract_error:
            raise ValueError(service.contract_error)
        payload = service.request("GET", "assets/search", params=params).json()
        total = None
        if isinstance(payload, dict):
            total = payload.get("total")
            if total is not None and (type(total) is not int or total < 0):
                raise ValueError("Invalid IT Advisor reported total")
            payload = next(
                (payload[k] for k in ("assets", "items", "results") if k in payload),
                None,
            )
        if not isinstance(payload, list) or any(
            not isinstance(r, dict)
            or not isinstance(r.get("id"), str)
            or not r["id"].strip()
            for r in payload
        ):
            raise ValueError("Invalid IT Advisor search response")
        if type(total) is int and (
            offset + len(payload) > total or (not payload and offset < total)
        ):
            raise ValueError("IT Advisor search ended before the reported total")
        return payload, total if type(total) is int else None

    def get_all_assets(
        self, limit=1000, type=None, include_details=False, query=None, offset=0
    ):
        criteria = {"q": query}
        if type:
            criteria["type"] = type
        rows, _ = self._search_page(criteria, limit, offset)
        return (
            [self.get_asset_details(row["id"]) for row in rows]
            if include_details
            else rows
        )

    def iter_assets(self, asset_type, query=None, page_size=100):
        for rows, _ in self.search_pages(asset_type, query, page_size):
            yield from rows

    def search_pages(self, asset_type, query=None, page_size=100):
        contract = transport().search_contract
        limit = page_size if contract.offset else max(1000, page_size)
        if contract.maximum is not None:
            limit = min(limit, contract.maximum)
        seen = set()
        expected_total = None
        while True:
            rows, total = self._search_page(
                {"type": asset_type, "q": query}, limit, len(seen)
            )
            if total is not None:
                if expected_total is not None and expected_total != total:
                    raise ValueError("IT Advisor inventory changed during pagination")
                expected_total = total
            if not rows:
                if expected_total is not None and len(seen) != expected_total:
                    raise ValueError(
                        "IT Advisor search did not return the reported total"
                    )
                yield [], total
                return
            for row in rows:
                if row["id"] in seen:
                    raise ValueError(
                        "IT Advisor returned a duplicate asset or repeated a page"
                    )
                seen.add(row["id"])
            yield rows, total
            if not contract.offset:
                if (expected_total is not None and len(seen) != expected_total) or (
                    expected_total is None and len(rows) >= limit
                ):
                    raise ValueError(
                        "IT Advisor search limit reached with no verified pagination"
                    )
                return

    def update_asset(self, asset_id, update_data):
        if isinstance(update_data, dict):
            update_data = [
                {
                    "op": "add",
                    "path": "/" + key.replace("~", "~0").replace("/", "~1"),
                    "value": value,
                }
                for key, value in update_data.items()
            ]
        if not isinstance(update_data, list) or not update_data:
            raise ValueError("Expected asset fields or JSON Patch operations")
        response = transport().asset(asset_id, "PATCH", json=update_data)
        return response.json() if response.content else {}

    def get_asset_details(self, asset_id):
        data = transport().asset(asset_id).json()
        if not isinstance(data, dict) or ("id" in data and data["id"] != asset_id):
            raise ValueError("Invalid IT Advisor asset detail response")
        return data


@click.command("dcim-check")
@with_appcontext
def check_dcim():
    """Check IT Advisor authentication and one read-only asset search."""
    service = transport()
    if not service.base:
        raise click.ClickException("DCIM_BASE_URL is required")
    try:
        rows = DCIMClient().get_all_assets(limit=1, type="server")
    except requests.HTTPError as error:
        raise click.ClickException(
            f"IT Advisor returned HTTP {error.response.status_code}"
        ) from error
    except (ValueError, requests.RequestException) as error:
        raise click.ClickException(
            f"IT Advisor connection or response failed ({type(error).__name__})"
        ) from error
    click.echo(
        f"IT Advisor search OK ({len(rows)} results). API docs: {service.base}/docs/index.html"
    )

from ..auth import transport


class DCIMClient:
    def search(self, params):
        response = transport().request("GET", "assets/search", params=params)
        rows = response.json()
        if not isinstance(rows, list):
            raise ValueError("Invalid asset search response")
        return rows

    def search_asset(self, search_params, include_details=True):
        params = dict(search_params)
        limit = params.pop("limit", 100)
        rows = self.search(
            {**params, "returnItemsLimit": limit, "include": "custom_properties"}
        )
        if not rows:
            return None
        return self.get_asset_details(rows[0]["id"]) if include_details else rows[0]

    def get_all_assets(
        self, limit=1000, type=None, include_details=False, query=None, offset=0
    ):
        params = {
            "returnItemsLimit": limit,
            "offset": offset,
            "include": "custom_properties",
        }
        if type:
            params["type"] = type
        if query:
            params["q"] = query
        rows = self.search(params)
        return (
            [self.get_asset_details(row["id"]) for row in rows]
            if include_details
            else rows
        )

    def iter_assets(self, asset_type, query=None, page_size=100):
        seen = set()
        while True:
            rows = self.get_all_assets(
                page_size, asset_type, query=query, offset=len(seen)
            )
            for row in rows:
                if not row.get("id") or row["id"] in seen:
                    raise ValueError("DCIM returned an incomplete or repeated page")
                seen.add(row["id"])
                yield row
            if len(rows) < page_size:
                return

    def update_asset(self, asset_id, update_data):
        response = transport().asset(asset_id, "PATCH", json=update_data)
        return response.json() if response.content else {}

    def get_asset_details(self, asset_id):
        return transport().asset(asset_id).json()

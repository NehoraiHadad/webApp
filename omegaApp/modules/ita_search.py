"""Search capabilities of the IT Advisor API selected by the deployment."""

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SearchContract:
    limit: str = "returnItemLimit"
    offset: str | None = None
    maximum: int | None = None
    version: str | None = None

    @classmethod
    def load(cls, filename):
        if not filename:
            return cls()
        spec = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
        paths = spec.get("paths", {})
        matches = [
            entry
            for path, entry in paths.items()
            if path.rstrip("/").endswith("/assets/search") and "get" in entry
        ]
        if len(matches) != 1:
            raise ValueError(
                "Expected one GET /assets/search in the IT Advisor OpenAPI JSON"
            )
        operation = matches[0]
        query = {}
        for param in operation.get("parameters", []) + operation["get"].get(
            "parameters", []
        ):
            if "$ref" in param:
                parts = param["$ref"].split("/")
                if parts[0] != "#":
                    raise ValueError("Export the IT Advisor spec with local references")
                param = spec
                for part in parts[1:]:
                    param = param[part.replace("~1", "/").replace("~0", "~")]
            if param.get("in") == "query":
                query[param["name"]] = param
        limit = next(
            (
                name
                for name in ("returnItemLimit", "returnItemsLimit", "limit")
                if name in query
            ),
            None,
        )
        if not limit:
            raise ValueError(
                "Unsupported IT Advisor search limit in the exported specification"
            )
        unknown_required = [
            name
            for name, param in query.items()
            if param.get("required") and name not in {limit, "offset", "type", "q"}
        ]
        if unknown_required:
            raise ValueError("Unsupported required IT Advisor search parameters")
        for key in (limit, "offset"):
            if key in query:
                schema = query[key].get("schema", query[key])
                if schema.get("type", "integer") != "integer" or (
                    key == "offset" and schema.get("minimum", 0) > 0
                ):
                    raise ValueError("Unsupported IT Advisor pagination parameter")
        param = query[limit]
        maximum = param.get("schema", param).get("maximum")
        if maximum is not None and (type(maximum) is not int or maximum < 1):
            raise ValueError("Invalid maximum for IT Advisor search limit")
        version = spec.get("info", {}).get("version")
        return cls(
            limit,
            "offset" if "offset" in query else None,
            maximum,
            str(version)[:100] if version is not None else None,
        )

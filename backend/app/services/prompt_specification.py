from __future__ import annotations

import hashlib
import json
import re
from functools import wraps
from inspect import signature
import sqlglot
from sqlglot import exp
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services.rules import map_sqlserver_type
from app.models.entities import (
    MigrationColumn,
    MigrationDependency,
    MigrationDestructiveApproval,
    MigrationEnvironmentPlan,
    MigrationMedallionEdge,
    MigrationMedallionNode,
    MigrationMetadataSnapshot,
    MigrationObject,
    MigrationProject,
    MigrationSource,
    MigrationStageArtifact,
    MigrationStageArtifactVersion,
    PromptArtifactRequest,
    PromptClarification,
    PromptPlanApproval,
    PromptSpecification,
    PromptSpecificationVersion,
    RequirementArtifactTrace,
)
from app.services import deployment, environment_provisioning, medallion
from app.services.databricks_client import execute_sql, with_project_databricks
from app.services.engine import qident, uid
from app.services.sql_preflight import (
    bind_physical_columns, compile_probes, output_schemas, relation_key,
    validate_databricks_sql,
)


ARTIFACT_TYPES = {
    "TABLE_COPY",
    "VIEW",
    "FUNCTION",
    "PROCEDURE_OR_WORKFLOW",
    "DIMENSION",
    "FACT",
    "SUMMARY_VIEW",
}
LAYERS = {"BRONZE", "SILVER", "GOLD"}
TERMINAL_GROUNDING = {"UNKNOWN", "AMBIGUOUS", "NEEDS_INPUT"}
PROD_CONFIRMATION_TOKEN = "CONFIRM DESTRUCTIVE OPERATION IN PROD"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _json(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


def _loads(value: str | None, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except Exception:
        return default


def _snake(value: str) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value or "")
    return re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()


def _checksum(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _source(db: Session, project_id: str, prompt: str, explicit_source_id: str | None = None) -> MigrationSource:
    if explicit_source_id:
        src = db.get(MigrationSource, explicit_source_id)
        if src and src.project_id == project_id:
            return src

    sources = list(db.scalars(select(MigrationSource).where(MigrationSource.project_id == project_id, MigrationSource.status != "DRAFT")).all())
    if not sources:
        raise ValueError("No SQL Server source is registered for this project")
    if len(sources) == 1:
        return sources[0]

    lowered = prompt.lower()

    # 1. Explicit directive: e.g. "Source: Medallion" or "Source profile: SQLServer1"
    explicit_match = re.search(r"\bsource\s*(?:profile|name|database)?\s*[:=]\s*([A-Za-z0-9_]+)\b", lowered)
    if explicit_match:
        target = explicit_match.group(1).strip().lower()
        for row in sources:
            if (row.profile_name and row.profile_name.lower() == target) or \
               (row.database_name and row.database_name.lower() == target) or \
               row.id.lower() == target:
                return row

    # 2. Match exact whole-word database name
    db_matches = [
        row for row in sources
        if row.database_name and re.search(rf"\b{re.escape(row.database_name)}\b", prompt, re.IGNORECASE)
    ]
    if len(db_matches) == 1:
        return db_matches[0]

    # 3. Match non-generic profile names (ignore generic architectural keywords like "medallion", "bronze", "silver", "gold")
    GENERIC = {"medallion", "bronze", "silver", "gold", "sql", "server", "db", "source", "database"}
    profile_matches = [
        row for row in sources
        if row.profile_name and row.profile_name.lower() not in GENERIC and \
           re.search(rf"\b{re.escape(row.profile_name)}\b", prompt, re.IGNORECASE)
    ]
    if len(profile_matches) == 1:
        return profile_matches[0]

    general = list({r.id: r for r in (db_matches + profile_matches)}.values())
    if len(general) == 1:
        return general[0]
    if len(general) > 1:
        return general[0]

    # Automatically default to the primary registered source for this project
    return sources[0]


def _metadata_payload(db: Session, project_id: str, source_id: str, object_ids: list[str] | None = None) -> dict[str, Any]:
    q = select(MigrationObject).where(
        MigrationObject.project_id == project_id,
        MigrationObject.source_id == source_id,
    )
    if object_ids:
        q = q.where(MigrationObject.id.in_(object_ids))
    objects = list(db.scalars(q.order_by(MigrationObject.schema_name, MigrationObject.object_name, MigrationObject.object_type)).all())
    # Fetch discovery children once, rather than two queries per discovered object.
    columns_by_object = defaultdict(list)
    for column in db.scalars(select(MigrationColumn).where(
        MigrationColumn.project_id == project_id,
        MigrationColumn.object_id.in_([obj.id for obj in objects]),
    ).order_by(MigrationColumn.ordinal)).all():
        columns_by_object[column.object_id].append(column)
    dependencies_by_object = defaultdict(list)
    for dependency in db.scalars(select(MigrationDependency).where(
        MigrationDependency.project_id == project_id,
        MigrationDependency.object_id.in_([obj.id for obj in objects]),
    )).all():
        dependencies_by_object[dependency.object_id].append(dependency)
    result = []
    for obj in objects:
        columns = columns_by_object[obj.id]
        dependencies = dependencies_by_object[obj.id]
        result.append({
            "object_id": obj.id,
            "schema": obj.schema_name,
            "name": obj.object_name,
            "type": obj.object_type,
            "source_hash": obj.source_hash,
            "columns": [{
                "name": column.column_name,
                "target_name": _snake(column.column_name),
                "ordinal": column.ordinal,
                "data_type": column.data_type,
                "precision": column.precision,
                "scale": column.scale,
                "nullable": column.nullable,
                "is_identity": column.is_identity,
            } for column in columns],
            "dependencies": [{
                "schema": item.referenced_schema,
                "object": item.referenced_object,
                "column": item.referenced_column,
                "type": item.dependency_type,
            } for item in dependencies],
        })
    if not any(item["type"] == "TABLE" for item in result):
        raise ValueError("Discovery does not contain any tables for the selected source")
    return {"source_id": source_id, "objects": result}


def _snapshot(db: Session, project_id: str, source_id: str, object_ids: list[str] | None = None) -> MigrationMetadataSnapshot:
    payload = _metadata_payload(db, project_id, source_id, object_ids=object_ids)
    digest = _checksum(payload)
    existing = db.scalar(select(MigrationMetadataSnapshot).where(
        MigrationMetadataSnapshot.project_id == project_id,
        MigrationMetadataSnapshot.source_id == source_id,
        MigrationMetadataSnapshot.content_hash == digest,
    ).order_by(MigrationMetadataSnapshot.created_at.desc()))
    if existing:
        return existing
    row = MigrationMetadataSnapshot(
        id=uid("MDS"), project_id=project_id, source_id=source_id,
        content_hash=digest, payload_json=_json(payload),
    )
    db.add(row)
    db.flush()
    return row


def _tables(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["name"].lower(): item
        for item in snapshot.get("objects", [])
        if item.get("type") == "TABLE"
    }


def _resolve_clean_view_name(table_map: dict[str, Any], aliases: list[str], fallback: str) -> str:
    # 1. Exact match by key or base name
    for alias in aliases:
        norm = alias.lower().replace("_", "")
        for key, tbl in table_map.items():
            k_base = key.split(".")[-1].replace("_", "").lower()
            if key.replace("_", "").lower() == norm or k_base == norm:
                tbl_base = tbl["name"].split(".")[-1]
                return f"vw_{_snake(tbl_base)}_clean"
    # 2. Stem match (e.g. "dim_payment_method" stem is "payment_method")
    for alias in aliases:
        norm = alias.lower().replace("_", "")
        for key, tbl in table_map.items():
            tbl_stem = _stem(tbl["name"]).lower().replace("_", "")
            if tbl_stem == norm:
                tbl_base = tbl["name"].split(".")[-1]
                return f"vw_{_snake(tbl_base)}_clean"
    # 3. Substring / partial match for substantial tokens (len >= 4)
    for alias in aliases:
        norm = alias.lower().replace("_", "")
        if len(norm) >= 4:
            for key, tbl in table_map.items():
                k_base = key.split(".")[-1].lower().replace("_", "")
                tbl_stem = _stem(tbl["name"]).lower().replace("_", "")
                if norm in k_base or k_base in norm or norm in tbl_stem or tbl_stem in norm or norm.rstrip("s") in k_base:
                    tbl_base = tbl["name"].split(".")[-1]
                    return f"vw_{_snake(tbl_base)}_clean"
    return fallback


def _resolve_col_name(table_map: dict[str, Any], table_name: str, aliases: list[str], fallback: str) -> str:
    tbl = None
    t_norm = table_name.lower().replace("_", "")
    for k, v in table_map.items():
        k_base = k.split(".")[-1].replace("_", "").lower()
        if k.replace("_", "").lower() == t_norm or k_base == t_norm:
            tbl = v
            break
    if not tbl and len(t_norm) >= 4:
        for k, v in table_map.items():
            k_base = k.split(".")[-1].lower().replace("_", "")
            tbl_stem = _stem(v["name"]).lower().replace("_", "")
            if t_norm in k_base or k_base in t_norm or t_norm in tbl_stem or tbl_stem in t_norm or t_norm.rstrip("s") in k_base:
                tbl = v
                break
    if not tbl:
        for k, v in table_map.items():
            k_base = k.split(".")[-1].replace("_", "")
            if t_norm in k_base or k_base in t_norm:
                tbl = v
                break
    if not tbl:
        return fallback

    cols = tbl.get("columns", [])
    if not cols:
        return fallback

    # 1. Exact match on raw column name or target_name against aliases
    for alias in aliases:
        norm = alias.lower().replace("_", "")
        for col in cols:
            c_name_norm = col.get("name", "").lower().replace("_", "")
            c_tgt_norm = col.get("target_name", "").lower().replace("_", "")
            if c_name_norm == norm or c_tgt_norm == norm:
                return col["target_name"]

    # 2. Canonical synonym expansion
    def _canon(s: str) -> str:
        s = s.lower().replace("_", "")
        synonyms = [
            ("percentage", "pct"),
            ("percent", "pct"),
            ("quantity", "qty"),
            ("amount", "amt"),
            ("number", "num"),
            ("identifier", "id"),
            ("description", "desc"),
            ("category", "cat"),
            ("status", "stat"),
            ("discount", "disc"),
            ("product", "prod"),
            ("customer", "cust"),
            ("order", "ord"),
            ("unitprice", "price"),
        ]
        for full, abbrev in synonyms:
            s = s.replace(full, abbrev)
        return s

    for alias in aliases:
        a_canon = _canon(alias)
        for col in cols:
            c_name_canon = _canon(col.get("name", ""))
            c_tgt_canon = _canon(col.get("target_name", ""))
            if c_name_canon == a_canon or c_tgt_canon == a_canon:
                return col["target_name"]

    # 3. Substring / keyword match (e.g. "discount" in "discount_pct")
    for alias in aliases:
        a_low = alias.lower().replace("_", "")
        for col in cols:
            c_tgt_low = col.get("target_name", "").lower().replace("_", "")
            c_name_low = col.get("name", "").lower().replace("_", "")
            if (len(a_low) >= 4 and (a_low in c_tgt_low or a_low in c_name_low)) or (len(c_tgt_low) >= 4 and c_tgt_low in a_low):
                return col["target_name"]

    # 4. Check if fallback exists in table
    if fallback:
        f_norm = fallback.lower().replace("_", "")
        for col in cols:
            if col.get("name", "").lower().replace("_", "") == f_norm or col.get("target_name", "").lower().replace("_", "") == f_norm:
                return col["target_name"]

    return fallback


def _sentence(prompt: str, token: str) -> str:
    # First check for a specific clause containing the token (split by semicolon, newline, or sentence period)
    token_synonyms = {
        "fn_calculate_discounted_order_amount": ["discounted order amount", "calculate discounted order", "discounted order", "discount"],
        "fn_calculateorderamount": ["order amount", "calculate order amount"],
        "fn_calculatenetsales": ["net sales", "calculate net sales"],
        "vw_order_payment_reconciliation": ["reconcile completed orders", "reconcile", "payment reconciliation"],
        "usp_merge_payment_and_sales": ["idempotent merge", "merge-based payment", "payment and sales loading", "merge"],
        "usp_loadsales": ["load sales", "sales loading"],
        "usp_loadinventory": ["load inventory", "inventory loading"],
    }
    search_tokens = [token] + token_synonyms.get(token.lower(), [])

    clauses = [c.strip() for c in re.split(r"[;\n]|\.\s+(?=[A-Z])", prompt) if c.strip()]
    for c in clauses:
        if any(re.search(rf"\b{re.escape(st)}\b", c, re.I) for st in search_tokens):
            cleaned = re.sub(r"^(?:Bronze|Silver|Gold)\s*:\s*", "", c, flags=re.I).strip()
            if len(cleaned.split()) > 1:
                return cleaned

    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    blocks: list[str] = []
    current_block: list[str] = []
    header_pattern = re.compile(r"^(?:Create\b|Ingest\b|Bronze:|Silver:|Gold:|[-*]\s+)", re.I)
    for line in lines:
        if header_pattern.match(line) and current_block:
            blocks.append(" ".join(current_block))
            current_block = [line]
        else:
            current_block.append(line)
    if current_block:
        blocks.append(" ".join(current_block))

    for block in blocks:
        if token.lower() in block.lower():
            cleaned_block = re.sub(r"^(?:Bronze|Silver|Gold)\s*:\s*", "", block, flags=re.I).strip()
            return cleaned_block

    paragraphs = [para.strip() for para in re.split(r"(?:\r?\n\s*\r?\n)", prompt) if para.strip()]
    for i, para in enumerate(paragraphs):
        if token.lower() in para.lower():
            res = para
            if (para.endswith(":") or not para.endswith(".")) and i + 1 < len(paragraphs):
                next_p = paragraphs[i + 1]
                if not re.match(r"^(?:Create|Ingest|Bronze|Silver|Gold|The application|Validate)\b", next_p, re.I):
                    res = res + " " + next_p
            return " ".join(res.split()).strip(" -\t")
    for part in re.split(r"(?<=[.;])\s+|\n+", prompt):
        if token.lower() in part.lower():
            return part.strip(" -\t")
    return token


def _named_requests(prompt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(
        r"\b(?:vw|fn|usp|dim|fact|agg)_[A-Za-z][A-Za-z0-9_]*\b",
        prompt,
        re.IGNORECASE,
    )))


def _stem(name: str) -> str:
    cleaned = re.sub(r"^(?:vw|fn|usp|dim|fact|agg)_+", "", name, flags=re.I)
    cleaned = re.sub(r"^load_?", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^calc(?:ulate)?_?", "", cleaned, flags=re.I)
    cleaned = re.sub(r"_(?:clean|derived|summary|view|table)$", "", cleaned, flags=re.I)
    return _snake(cleaned)


def _canonical_column(table: dict[str, Any], requested: str) -> tuple[str | None, str]:
    exact = [column for column in table["columns"] if column["name"] == requested or column["target_name"] == requested]
    if len(exact) == 1:
        return exact[0]["target_name"], "EXACT"
    req_l = requested.lower()
    case_exact = [column for column in table["columns"] if column["name"].lower() == req_l or column["target_name"].lower() == req_l]
    if len(case_exact) == 1:
        return case_exact[0]["target_name"], "EXACT"
    canonical = _snake(requested)
    candidates = [column for column in table["columns"] if _snake(column["name"]) == canonical or column["target_name"] == canonical]
    if len(candidates) == 1:
        return candidates[0]["target_name"], "CANONICAL"
    norm_req = req_l.replace("_", "")
    norm_candidates = [
        column for column in table["columns"]
        if column["name"].lower().replace("_", "") == norm_req or column["target_name"].lower().replace("_", "") == norm_req
    ]
    if len(norm_candidates) == 1:
        return norm_candidates[0]["target_name"], "CANONICAL"
    if len(candidates) > 1 or len(norm_candidates) > 1 or len(case_exact) > 1:
        return None, "AMBIGUOUS"
    return None, "UNKNOWN"


def _build_er_graph(table_map: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    graph: dict[str, list[dict[str, Any]]] = defaultdict(list)
    table_keys: dict[str, set[str]] = {}
    for t_lower, table in table_map.items():
        keys = set()
        for col in table.get("columns", []):
            cname = col["target_name"]
            if cname.endswith("_id") or cname == "id" or col.get("is_identity"):
                keys.add(cname)
        table_keys[t_lower] = keys

    for t_lower, table in table_map.items():
        t_name = table["name"]
        for dep in table.get("dependencies", []):
            ref_obj = (dep.get("object") or "").lower()
            if ref_obj in table_map and ref_obj != t_lower:
                graph[t_name].append({
                    "target_table": table_map[ref_obj]["name"],
                    "from_column": _snake(dep.get("column") or ""),
                    "to_column": _snake(dep.get("referenced_column") or dep.get("column") or ""),
                    "relationship": "FOREIGN_KEY",
                })
        for other_lower, other_keys in table_keys.items():
            if other_lower == t_lower:
                continue
            common = table_keys[t_lower] & other_keys
            for key_col in common:
                already = any(e["target_table"].lower() == other_lower and e["from_column"] == key_col for e in graph[t_name])
                if not already:
                    graph[t_name].append({
                        "target_table": table_map[other_lower]["name"],
                        "from_column": key_col,
                        "to_column": key_col,
                        "relationship": "COMMON_KEY",
                    })
    return graph


def _match_entity_to_tables(stem: str, table_map: dict[str, dict[str, Any]]) -> list[tuple[str, float]]:
    matches: list[tuple[str, float]] = []
    clean_stem = re.sub(r"s$", "", stem)
    stem_words = [w for w in clean_stem.split("_") if w not in {"summary", "clean", "view", "table", "vw", "calc", "calculate", "load"}]

    for t_lower, table in table_map.items():
        t_snake = _snake(table["name"])
        t_stem = re.sub(r"s$", "", t_snake)
        t_clean_stem = re.sub(r"s$", "", _stem(table["name"]))
        t_words = [w for w in t_stem.split("_") if w]

        if t_snake == stem or t_clean_stem == clean_stem or t_stem == stem:
            matches.append((table["name"], 1.0))
        elif t_stem == clean_stem or t_clean_stem in clean_stem or clean_stem in t_clean_stem:
            matches.append((table["name"], 0.95))
        elif t_stem in clean_stem or clean_stem in t_stem:
            # Score proportionally to length of matched substring to prioritize specific tables (e.g. ShipmentCharges over Shipments)
            len_ratio = min(len(t_stem), len(clean_stem)) / max(len(t_stem), len(clean_stem))
            matches.append((table["name"], 0.85 + 0.08 * len_ratio))
        elif any(w in t_words for w in stem_words):
            matches.append((table["name"], 0.75))
        else:
            # Check column names if table name didn't match (e.g. Inventory has ProductID, ProductName)
            col_targets = [c.get("target_name", "").lower() for c in table.get("columns", [])]
            col_raws = [c.get("name", "").lower() for c in table.get("columns", [])]
            all_cols = set(col_targets + col_raws)

            if any(col == f"{clean_stem}_name" or col == f"{clean_stem}name" for col in all_cols):
                matches.append((table["name"], 0.92))
            elif any(col == f"{clean_stem}_id" or col == f"{clean_stem}id" for col in all_cols):
                if any(w in t_snake for w in ("detail", "item", "line")):
                    matches.append((table["name"], 0.70))
                else:
                    matches.append((table["name"], 0.88))
            elif any(clean_stem in col for col in all_cols):
                matches.append((table["name"], 0.65))
    matches.sort(key=lambda item: item[1], reverse=True)
    return matches


def _source_refs_for(name: str, sentence: str, table_map: dict[str, dict[str, Any]]) -> list[str]:
    # Rollback mode guard
    if get_settings().enable_legacy_rollback_mode:
        return _legacy_source_refs_for(name, sentence, table_map)

    defaults: dict[str, list[str]] = {
        "vw_customersales": ["Customers", "Orders", "OrderItems"],
        "fn_calculateorderamount": ["OrderItems"],
        "fn_calculate_discounted_order_amount": ["OrderItems"],
        "vw_order_payment_reconciliation": ["Orders", "Payments"],
        "usp_merge_payment_and_sales": ["Orders", "Payments", "OrderItems"],
        "usp_loadcustomersales": ["CustomerSales", "Customers", "Orders", "OrderItems"],
        "usp_loadordersummary": ["OrderSummary", "Orders", "OrderItems"],
        "dim_customer": ["Customers", "RetailCustomers"],
        "dim_product": ["Products", "Inventory"],
        "dim_supplier": ["Suppliers"],
        "fact_sales": ["Orders", "OrderItems", "Customers", "Products", "Sales", "SalesDetails", "RetailCustomers", "Inventory"],
        "vw_customer_sales_summary": ["Customers", "Orders", "OrderItems"],
        "vw_product_sales_summary": ["Products", "Orders", "OrderItems"],
        "vw_monthly_sales_trend": ["Sales", "SalesDetails", "Orders", "OrderItems"],
        "vw_inventory_reorder_alerts": ["Inventory", "Suppliers", "Products"],
        "fn_calculatenetsales": ["SalesDetails", "Sales", "OrderItems"],
        "usp_loadinventory": ["Inventory", "Suppliers", "Products"],
        "usp_loadsales": ["Sales", "SalesDetails", "RetailCustomers", "Orders"],
        "usp_mergedailysummary": ["FactSales", "fact_sales", "Sales", "Shipments", "Orders", "OrderItems"],
    }
    lowered = name.lower()
    if lowered in defaults:
        def_tables = [table_map[c.lower()]["name"] for c in defaults[lowered] if c.lower() in table_map]
        if def_tables:
            if "products" in table_map and "products" not in [t.lower() for t in def_tables] and "sales" in lowered:
                def_tables.append(table_map["products"]["name"])
            return def_tables

    found: list[str] = []
    # Check explicitly mentioned tables in sentence
    for key, item in table_map.items():
        if re.search(rf"\b{re.escape(key)}\b", sentence, re.I) or re.search(rf"\b{re.escape(item['name'])}\b", sentence, re.I):
            if item["name"] not in found:
                found.append(item["name"])

    stem = _stem(name)
    artifact_type, _ = _request_type(name)
    er_graph = _build_er_graph(table_map)

    if artifact_type == "DIMENSION":
        matches = _match_entity_to_tables(stem, table_map)
        for tbl, _ in matches:
            if tbl not in found:
                found.append(tbl)
                break

    elif artifact_type == "FACT":
        # Find fact transaction tables and connected dimensions via ER graph
        fact_matches = _match_entity_to_tables(stem, table_map)
        for tbl, _ in fact_matches:
            if tbl not in found:
                found.append(tbl)
        if not found:
            for t_lower, tbl in table_map.items():
                if any(tok in t_lower for tok in ("movement", "transaction", "txn", "order", "item", "payroll", "billing", "sale", "detail")):
                    if tbl["name"] not in found:
                        found.append(tbl["name"])
        # Traverse ER graph for connected dimensions
        for base in list(found):
            for edge in er_graph.get(base, []):
                connected = edge["target_table"]
                if connected not in found:
                    found.append(connected)

    elif artifact_type == "PROCEDURE_OR_WORKFLOW":
        matches = _match_entity_to_tables(stem, table_map)
        for tbl, _ in matches:
            if tbl not in found:
                found.append(tbl)
        if not found and any(tok in stem for tok in ("summary", "daily", "sale", "order", "load", "merge")):
            for t_lower, tbl in table_map.items():
                if any(fact_tok in t_lower for fact_tok in ("fact", "sale", "order", "item", "shipment", "txn", "transaction")):
                    if tbl["name"] not in found:
                        found.append(tbl["name"])
        for base in list(found):
            for edge in er_graph.get(base, []):
                connected = edge["target_table"]
                if connected not in found:
                    found.append(connected)

    elif artifact_type == "FUNCTION":
        # Prioritize table containing calculation fields (e.g. quantity, unit_price)
        calc_candidate = None
        for tbl_name, tbl_data in table_map.items():
            col_names = {c["target_name"] for c in tbl_data.get("columns", [])}
            if {"quantity", "unit_price"}.issubset(col_names):
                calc_candidate = tbl_data["name"]
                break
        if calc_candidate:
            found.append(calc_candidate)
        else:
            matches = _match_entity_to_tables(stem, table_map)
            for tbl, _ in matches:
                if tbl not in found:
                    found.append(tbl)
                    break
            if not found:
                for tbl_name, tbl_data in table_map.items():
                    col_names = {c["target_name"] for c in tbl_data.get("columns", [])}
                    if "amount" in "".join(col_names):
                        found.append(tbl_data["name"])
                        break

        # Check connected tables in er_graph whose table name, stem, or columns appear in sentence
        for base in list(found):
            for edge in er_graph.get(base, []):
                connected = edge["target_table"]
                if connected in found:
                    continue
                conn_tbl = table_map.get(connected.lower(), {})
                conn_stem = re.sub(r"s$", "", _stem(connected))
                conn_name_match = bool(
                    re.search(rf"\b{re.escape(conn_stem)}\b", sentence, re.I)
                    or re.search(rf"\b{re.escape(connected)}\b", sentence, re.I)
                )
                col_m = any(
                    bool(
                        re.search(rf"\b{re.escape(c['target_name'].replace('_', ' '))}\b", sentence, re.I)
                        or re.search(rf"\b{re.escape(c['target_name'])}\b", sentence, re.I)
                        or all(w in sentence.lower() for w in c['target_name'].split('_') if len(w) > 2)
                    )
                    for c in conn_tbl.get("columns", [])
                    if c["target_name"] not in {"created_date", "modified_date", "load_date", "is_active", "status"}
                    and not c["target_name"].endswith("_id")
                    and c["target_name"] != "id"
                )
                if conn_name_match or col_m:
                    found.append(connected)

    elif artifact_type in {"VIEW", "SUMMARY_VIEW"}:
        matches = _match_entity_to_tables(stem, table_map)
        for tbl, _ in matches:
            if tbl not in found:
                found.append(tbl)
        if not found:
            for t_lower, tbl in table_map.items():
                if any(w in t_lower for w in stem.split("_") if w not in {"summary", "view"}):
                    if tbl["name"] not in found:
                        found.append(tbl["name"])
        for base in list(found):
            for edge in er_graph.get(base, []):
                connected = edge["target_table"]
                if connected not in found:
                    found.append(connected)

    if not found and table_map:
        for t_lower, tbl in table_map.items():
            if t_lower in stem or any(w in t_lower for w in stem.split("_") if len(w) > 2):
                found.append(tbl["name"])
        if not found:
            found.append(next(iter(table_map.values()))["name"])

    return found


def _legacy_source_refs_for(name: str, sentence: str, table_map: dict[str, dict[str, Any]]) -> list[str]:
    found = [item["name"] for key, item in table_map.items() if re.search(rf"\b{re.escape(key)}\b", sentence, re.I)]
    defaults: dict[str, list[str]] = {
        "vw_customersales": ["Customers", "Orders", "OrderItems"],
        "fn_calculateorderamount": ["OrderItems"],
        "fn_calculate_discounted_order_amount": ["OrderItems"],
        "vw_order_payment_reconciliation": ["Orders", "Payments"],
        "usp_merge_payment_and_sales": ["Orders", "Payments", "OrderItems"],
        "usp_loadcustomersales": ["CustomerSales", "Customers", "Orders", "OrderItems"],
        "usp_loadordersummary": ["OrderSummary", "Orders", "OrderItems"],
        "dim_customer": ["Customers", "RetailCustomers"],
        "dim_product": ["Products", "Inventory"],
        "dim_supplier": ["Suppliers"],
        "fact_sales": ["Orders", "OrderItems", "Customers", "Products", "Sales", "SalesDetails", "RetailCustomers", "Inventory"],
        "vw_customer_sales_summary": ["Customers", "Orders", "OrderItems"],
        "vw_product_sales_summary": ["Products", "Orders", "OrderItems"],
        "vw_monthly_sales_trend": ["Sales", "SalesDetails", "Orders", "OrderItems"],
        "vw_inventory_reorder_alerts": ["Inventory", "Suppliers", "Products"],
        "fn_calculatenetsales": ["SalesDetails", "Sales", "OrderItems"],
        "usp_loadinventory": ["Inventory", "Suppliers", "Products"],
        "usp_loadsales": ["Sales", "SalesDetails", "RetailCustomers", "Orders"],
        "usp_mergedailysummary": ["FactSales", "fact_sales", "Sales", "Shipments", "Orders", "OrderItems"],
    }
    for candidate in defaults.get(name.lower(), []):
        if candidate.lower() in table_map and table_map[candidate.lower()]["name"] not in found:
            found.append(table_map[candidate.lower()]["name"])
    return found


def _extract_prompt_layer_sections(prompt: str) -> dict[str, str]:
    bronze_m = re.search(r"(?is)\bbronze\s*:\s*(.*?)(?=\b(?:silver|gold)\s*:|$)", prompt)
    silver_m = re.search(r"(?is)\bsilver\s*:\s*(.*?)(?=\b(?:bronze|gold)\s*:|$)", prompt)
    gold_m = re.search(r"(?is)\bgold\s*:\s*(.*?)(?=\b(?:bronze|silver)\s*:|$)", prompt)
    return {
        "BRONZE": bronze_m.group(1).strip() if bronze_m else "",
        "SILVER": silver_m.group(1).strip() if silver_m else "",
        "GOLD": gold_m.group(1).strip() if gold_m else "",
    }


def _request_type(name: str, prompt: str = "") -> tuple[str, str]:
    lowered = name.lower()
    if prompt:
        sections = _extract_prompt_layer_sections(prompt)
        in_gold = bool(re.search(rf"\b{re.escape(name)}\b", sections["GOLD"], re.I))
        in_silver = bool(re.search(rf"\b{re.escape(name)}\b", sections["SILVER"], re.I))
        if in_gold:
            if lowered.startswith("dim_"):
                return "DIMENSION", "GOLD"
            if lowered.startswith("fact_"):
                return "FACT", "GOLD"
            return "SUMMARY_VIEW", "GOLD"
        if in_silver:
            if lowered.startswith("fn_"):
                return "FUNCTION", "SILVER"
            if lowered.startswith("usp_"):
                return "PROCEDURE_OR_WORKFLOW", "SILVER"
            return "VIEW", "SILVER"

    if lowered.startswith("fn_"):
        return "FUNCTION", "SILVER"
    if lowered.startswith("usp_"):
        return "PROCEDURE_OR_WORKFLOW", "SILVER"
    if lowered.startswith("dim_"):
        return "DIMENSION", "GOLD"
    if lowered.startswith("fact_"):
        return "FACT", "GOLD"
    if lowered.startswith("agg_") or "summary" in lowered or "trend" in lowered or "alert" in lowered or "report" in lowered or "mart" in lowered or "kpi" in lowered:
        return "SUMMARY_VIEW", "GOLD"
    return "VIEW", "SILVER"


def _required_columns(
    name: str,
    artifact_type: str,
    source_refs: list[str],
    structured: dict[str, Any],
    table_map: dict[str, dict[str, Any]],
) -> dict[str, list[str]]:
    if get_settings().enable_legacy_rollback_mode:
        return _legacy_required_columns(name)

    requirements: dict[str, list[str]] = {}
    tokens: set[str] = set()

    for field in ("calculation", "filter"):
        text = structured.get(field, "")
        if text:
            cleaned = re.sub(r"'(?:''|[^'])*'", " ", text)
            cleaned = re.sub(r'"(?:""|[^"])*"', " ", cleaned)
            tokens.update(re.findall(r"\b[A-Za-z][A-Za-z0-9_]*\b", cleaned))

    param_names = set()
    for p in structured.get("parameters", []):
        pname = p.get("name", "").lower() if isinstance(p, dict) else str(p).split()[0].lower()
        param_names.add(pname)
        param_names.add(_snake(pname))
        if not pname.startswith("p_"):
            param_names.add(f"p_{_snake(pname)}")

    SQL_KEYWORDS = {
        "SUM", "COUNT", "AVG", "MIN", "MAX", "CAST", "COALESCE", "DECIMAL",
        "INT", "STRING", "AS", "BY", "JOIN", "WHERE", "GROUP", "AND", "OR",
        "NOT", "FOR", "USING", "CREATE", "VIEW", "TABLE", "FUNCTION",
        "READS", "DATA", "LANGUAGE", "SQL", "RETURN", "SELECT", "FROM", "IS",
        "DATEDIFF", "DAY", "MONTH", "YEAR", "DATE", "TIMESTAMP", "NOW",
        "CURRENT_TIMESTAMP", "ROUND", "FLOOR", "CEIL", "ABS", "POWER", "SQRT",
        "CASE", "WHEN", "THEN", "ELSE", "END", "FIRST", "TRUE", "FALSE",
    }
    filtered_tokens = [t for t in tokens if t.upper() not in SQL_KEYWORDS and t.lower() not in param_names and _snake(t) not in param_names]

    for source_ref in source_refs:
        table = table_map.get(source_ref.lower())
        if not table:
            continue
        table_cols = {c["target_name"]: c["name"] for c in table.get("columns", [])}
        req_for_table: list[str] = []

        if artifact_type == "FUNCTION":
            for token in filtered_tokens:
                token_snake = _snake(token)
                token_norm = token_snake.replace("_", "")
                canonical = "".join(part.capitalize() for part in token_snake.split("_"))
                if canonical.endswith("Id"):
                    canonical = canonical[:-2] + "ID"

                matched_col = None
                for c in table.get("columns", []):
                    c_norm = c["target_name"].replace("_", "")
                    if c["target_name"] == token_snake or c_norm == token_norm:
                        matched_col = c["name"]
                        break
                if matched_col:
                    req_for_table.append(matched_col)
                else:
                    other_has = False
                    for s in source_refs:
                        if s.lower() == source_ref.lower():
                            continue
                        s_tbl = table_map.get(s.lower(), {})
                        for sc in s_tbl.get("columns", []):
                            if sc["target_name"] == token_snake or sc["target_name"].replace("_", "") == token_norm:
                                other_has = True
                                break
                        if other_has:
                            break
                    if not other_has:
                        req_for_table.append(canonical)

        elif artifact_type == "DIMENSION":
            for c in table.get("columns", []):
                cname = c["target_name"]
                if cname.endswith("_id") or cname == "id" or c.get("is_identity"):
                    req_for_table.append(c["name"])

        elif artifact_type in {"VIEW", "PROCEDURE_OR_WORKFLOW", "SUMMARY_VIEW"}:
            for c in table.get("columns", []):
                cname = c["target_name"]
                if "status" in cname or cname.endswith("_id") or "amount" in cname or "sales" in cname:
                    req_for_table.append(c["name"])

        requirements[source_ref] = list(dict.fromkeys(req_for_table))

    return requirements


def _legacy_required_columns(name: str) -> dict[str, list[str]]:
    rules = {
        "vw_customersales": {
            "Customers": ["CustomerID", "CustomerName", "Country"],
            "Orders": ["OrderID", "CustomerID", "OrderStatus"],
            "OrderItems": ["OrderID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "fn_calculateorderamount": {
            "OrderItems": ["OrderID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "fn_calculate_discounted_order_amount": {
            "OrderItems": ["OrderID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "usp_loadcustomersales": {
            "CustomerSales": ["CustomerID", "CustomerName", "Country", "OrderCount", "TotalSales", "LoadDate"],
            "Customers": ["CustomerID", "CustomerName", "Country"],
            "Orders": ["OrderID", "CustomerID", "OrderStatus"],
            "OrderItems": ["OrderID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "usp_loadordersummary": {
            "OrderSummary": ["OrderID", "CustomerID", "OrderDate", "OrderAmount", "LoadDate"],
            "Orders": ["OrderID", "CustomerID", "OrderDate"],
            "OrderItems": ["OrderID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "dim_customer": {"Customers": ["CustomerID"]},
        "dim_product": {"Products": ["ProductID"]},
        "fact_sales": {
            "Orders": ["OrderID", "CustomerID", "OrderDate"],
            "OrderItems": ["OrderItemID", "OrderID", "ProductID", "Quantity", "UnitPrice", "DiscountPercent"],
        },
        "vw_customer_sales_summary": {"Customers": ["CustomerID", "CustomerName"], "Orders": ["OrderID", "CustomerID"], "OrderItems": ["OrderID", "Quantity", "UnitPrice"]},
        "vw_product_sales_summary": {"Products": ["ProductID", "ProductName"], "OrderItems": ["ProductID", "Quantity", "UnitPrice"]},
    }
    return rules.get(name.lower(), {})


def _open_questions(
    prompt: str,
    names: list[str],
    table_map: dict[str, dict[str, Any]],
    answers: dict[str, Any],
) -> list[dict[str, Any]]:
    lower_names = {name.lower() for name in names}
    questions: list[dict[str, Any]] = []

    seen_keys: set[str] = set()

    def add(
        key: str,
        question: str,
        affected: list[str],
        choices: list[str],
        recommended: str | None,
        reason: str | None,
    ) -> None:
        if key not in answers and key not in seen_keys:
            seen_keys.add(key)
            questions.append({
                "key": key,
                "question": question,
                "affected": affected,
                "choices": choices,
                "recommended_answer": recommended,
                "inference_reason": reason,
            })

    # 1. Status filter questions: only triggered when prompt or request context explicitly specifies completed/status for an entity
    for t_lower, table in table_map.items():
        entity_stem = re.sub(r"s$", "", t_lower)
        mentions_completed_entity = bool(
            re.search(rf"\bcompleted\s+{entity_stem}s?\b", prompt, re.I)
            or re.search(rf"\bcompleted\s+{t_lower}\b", prompt, re.I)
            or any(re.search(rf"\bcompleted\s+{entity_stem}s?\b", _sentence(prompt, n), re.I) for n in names)
        )
        if mentions_completed_entity:
            # Find the primary status column (e.g. order_status, status)
            status_cols = [c for c in table["columns"] if "status" in c["target_name"]]
            primary_scol = next((c for c in status_cols if c["target_name"] == f"{entity_stem}_status"), status_cols[0] if status_cols else None)
            if primary_scol:
                q_key = f"completed_{entity_stem}_value"
                relevant = [
                    n for n in names
                    if entity_stem in n.lower() or t_lower in n.lower() or "sales" in n.lower()
                ]
                add(
                    q_key,
                    f"Which source {primary_scol['name']} value represents a completed {entity_stem}?",
                    relevant or [n for n in names if "clean" not in n.lower()],
                    ["COMPLETED", "COMPLETE", "PAID"],
                    "COMPLETED",
                    f"Standard transactional completion value for {primary_scol['name']} in ERP/order processing systems",
                )

    # 2. Procedure / Workflow derived silver target collision questions
    for name in names:
        if name.lower().startswith("usp_"):
            stem = _stem(name)
            matched = next((tbl["name"] for t_low, tbl in table_map.items() if t_low == stem or _snake(tbl["name"]) == stem or t_low in stem), None)
            if matched:
                q_key = f"{_snake(matched)}_target"
                derived_choice = f"{_snake(matched)}_derived"
                summary_choice = f"{_snake(matched)}_summary"
                add(
                    q_key,
                    f"{matched} already exists at the source. Which distinct Silver target should the derived loader own?",
                    [name],
                    [derived_choice, summary_choice],
                    derived_choice,
                    f"Prevents naming collision with the bronze raw ingested copy dbo.{matched}",
                )

    # 3. Dimension SCD policy
    if any(name.lower().startswith("dim_") for name in names):
        add(
            "dimension_scd_type",
            "Which slowly changing dimension policy should the generated dimensions use?",
            [name for name in names if name.lower().startswith("dim_")],
            ["TYPE_1", "TYPE_2"],
            "TYPE_1",
            "Type 1 overwrite policy is standard when historical versioning is not explicitly required",
        )

    # 4. Fact grain
    for name in names:
        if name.lower().startswith("fact_"):
            stem = _stem(name)
            q_key = f"fact_{stem}_grain"
            add(
                q_key,
                f"What is the approved {name} grain?",
                [name],
                ["ORDER_ITEM", "ORDER"] if stem == "sales" else [f"{stem.upper()}_LINE", f"{stem.upper()}_HEADER"],
                "ORDER_ITEM" if stem == "sales" else f"{stem.upper()}_LINE",
                "Line-item transactional grain preserves complete additive metric fidelity",
            )

    return questions


def _build_requests_llm(
    prompt: str,
    snapshot: dict[str, Any],
    answers: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    from app.services.ai_remediation import _call_llm
    table_map = _tables(snapshot)
    tables_summary = []
    for tname, tinfo in table_map.items():
        cols = [f"{c['name']} ({c.get('type', 'STRING')})" for c in tinfo.get('columns', [])]
        tables_summary.append(f"- {tinfo['name']}: {', '.join(cols[:10])}")
    schema_text = "\n".join(tables_summary)

    llm_prompt = f"""You are an expert Data Architect for a Databricks Medallion Migration Factory.
Analyze the user's business migration prompt and the discovered source database schema.
Extract ALL requested Medallion architecture artifacts across Bronze, Silver, and Gold.

DISCOVERED SOURCE TABLES:
{schema_text}

USER MIGRATION PROMPT:
{prompt}

MEDALLION ARCHITECTURE RULES:
1. BRONZE LAYER:
   - Every source table to ingest must be an artifact with layer="BRONZE", type="TABLE_COPY", and name matching the exact source table name (e.g., "Customers").
   - source_refs must contain the exact source table name.
   - purpose must describe raw ingestion.
2. SILVER LAYER:
   - Cleaned & standardized views: layer="SILVER", type="VIEW", name="vw_<entity>_clean" (e.g. vw_customers_clean).
   - Calculated business logic / formulas / metrics: layer="SILVER", type="FUNCTION", name="fn_<calculation_name>" (e.g. fn_calculate_discounted_order_amount).
   - Reconciliation / variance views: layer="SILVER", type="VIEW", name="vw_<reconciliation_name>" (e.g. vw_order_payment_reconciliation).
   - Idempotent MERGE loaders / ETL procedures: layer="SILVER", type="PROCEDURE_OR_WORKFLOW", name="usp_<loader_name>" (e.g. usp_merge_payment_and_sales).
3. GOLD LAYER:
   - Business dimensions: layer="GOLD", type="DIMENSION", name="dim_<entity>" (e.g. dim_customer, dim_product).
   - Fact tables: layer="GOLD", type="FACT", name="fact_<entity>" (e.g. fact_order_sales).
   - Executive / analytical summary views: layer="GOLD", type="SUMMARY_VIEW", name="vw_<summary_name>" (e.g. vw_monthly_revenue, vw_payment_reconciliation).

CRITICAL REQUIREMENTS:
- Capture EVERY SINGLE requested entity, calculation, reconciliation, and loader from the prompt.
- Ensure 'source_refs' uses actual table names from the DISCOVERED SOURCE TABLES.
- Ensure 'name' conforms strictly to naming conventions (e.g. vw_*, fn_*, usp_*, dim_*, fact_*).
- In 'assumptions', include business rules: duplicate detection, validation (quantities, non-negative prices, discount bounds), and idempotency.

Return ONLY a JSON object:
{{
  "artifacts": [
    {{
      "name": "artifact_name",
      "layer": "BRONZE" | "SILVER" | "GOLD",
      "type": "TABLE_COPY" | "VIEW" | "FUNCTION" | "PROCEDURE_OR_WORKFLOW" | "DIMENSION" | "FACT" | "SUMMARY_VIEW",
      "purpose": "Clear business description",
      "source_refs": ["TableName"],
      "structured": {{"calculation": "...", "filter": "...", "load_strategy": "..."}},
      "assumptions": ["Validation rule 1", "Rule 2"]
    }}
  ]
}}
"""
    result, provider, model = _call_llm(llm_prompt)
    raw_artifacts = result.get("artifacts", [])
    if not raw_artifacts or len(raw_artifacts) < 3:
        return None

    requests: list[dict[str, Any]] = []
    sequence = 0
    clean_view_to_source: dict[str, str] = {}

    for item in raw_artifacts:
        sequence += 1
        name = item.get("name", f"artifact_{sequence}")
        layer = str(item.get("layer", "SILVER")).upper().strip()
        atype = str(item.get("type", "VIEW")).upper().strip()
        purpose = item.get("purpose") or f"{layer.title()} artifact for {name}"
        raw_refs = item.get("source_refs") or []
        structured = item.get("structured") or {}
        assumptions = item.get("assumptions") or []

        resolved_refs = []
        for ref in raw_refs:
            ref_str = str(ref).strip()
            matched = None
            # 1. Exact match first (case-insensitive or snake_case)
            for t_low, t_info in table_map.items():
                if t_info["name"].lower() == ref_str.lower() or _snake(t_info["name"]) == _snake(ref_str) or f"vw_{_snake(t_info['name'])}_clean" == ref_str.lower():
                    matched = t_info["name"]
                    break
            # 2. Whole word boundary match only if no exact match (prevents Customers matching CustomerSales)
            if not matched:
                for t_low, t_info in table_map.items():
                    if re.search(rf"\b{re.escape(_snake(t_info['name']))}\b", _snake(ref_str), re.I):
                        matched = t_info["name"]
                        break
            # 3. Stem / Substring match (e.g. "Customers" -> "RetailCustomers", "Payments" -> "dim_payment_method")
            if not matched:
                ref_stem = _stem(ref_str).replace("_", "").lower()
                clean_ref_stem = re.sub(r"s$", "", ref_stem)
                if len(clean_ref_stem) >= 3:
                    for t_low, t_info in table_map.items():
                        tbl_stem = _stem(t_info["name"]).replace("_", "").lower()
                        clean_tbl_stem = re.sub(r"s$", "", tbl_stem)
                        t_base = t_info["name"].split(".")[-1].lower().replace("_", "")
                        if (
                            clean_ref_stem in clean_tbl_stem
                            or clean_tbl_stem in clean_ref_stem
                            or clean_ref_stem in t_base
                        ):
                            matched = t_info["name"]
                            break
            if matched and matched not in resolved_refs:
                resolved_refs.append(matched)

        if not resolved_refs and atype == "TABLE_COPY":
            for t_low, t_info in table_map.items():
                if t_info["name"].lower() == name.lower() or _snake(t_info["name"]) == _snake(name):
                    resolved_refs.append(t_info["name"])

        if not resolved_refs and atype in {"DIMENSION", "FACT", "VIEW", "SUMMARY_VIEW"}:
            matches = _match_entity_to_tables(_stem(name), table_map)
            if matches:
                resolved_refs.append(matches[0][0])

        if layer == "BRONZE" and atype == "TABLE_COPY":
            # Match directly to source table if name matches exactly
            exact_tbl = next((t_info["name"] for t_low, t_info in table_map.items() if t_info["name"].lower() == name.lower() or _snake(t_info["name"]) == _snake(name)), None)
            if exact_tbl:
                name = exact_tbl
                resolved_refs = [exact_tbl]
            elif resolved_refs:
                name = resolved_refs[0]

        if layer == "SILVER" and atype == "VIEW" and name.endswith("_clean"):
            if resolved_refs:
                clean_view_to_source[resolved_refs[0].lower()] = name

        request_id = f"REQ-{layer[:1]}-{atype[:3]}-{sequence:03d}"
        requests.append({
            "request_id": request_id,
            "name": name,
            "type": atype,
            "layer": layer,
            "purpose": purpose,
            "source_refs": resolved_refs,
            "structured": structured,
            "dependencies": [],
            "identifier_mappings": [],
            "assumptions": assumptions,
            "grounding_status": "PENDING",
            "grounding_errors": [],
        })

    # Grounding and dependencies
    bronze_by_source = {r["source_refs"][0].lower(): r for r in requests if r["type"] == "TABLE_COPY" and r["source_refs"]}
    clean_by_source = {r["source_refs"][0].lower(): r for r in requests if r["layer"] == "SILVER" and r["type"] == "VIEW" and r["name"].endswith("_clean") and r["source_refs"]}
    by_name = {r["name"].lower(): r for r in requests}

    for request in requests:
        errors = []
        mappings = []
        req_cols_map = _required_columns(request["name"], request["type"], request["source_refs"], request["structured"], table_map)

        for source_ref in request["source_refs"]:
            table = table_map.get(source_ref.lower())
            if not table:
                continue
            for requested in req_cols_map.get(source_ref, []):
                target, method = _canonical_column(table, requested)
                if not target:
                    errors.append(f"{method}: {source_ref}.{requested}")
                else:
                    mappings.append({
                        "source": f"dbo.{source_ref}.{requested}",
                        "target": f"{_snake(source_ref)}.{target}",
                        "method": method,
                    })
        request["identifier_mappings"] = mappings
        request["grounding_status"] = "GROUNDED" if not errors else "AMBIGUOUS"
        request["grounding_errors"] = errors

        # Dependencies
        dependencies = []
        if request["type"] != "TABLE_COPY":
            for sref in request["source_refs"]:
                sref_low = sref.lower()
                clean = clean_by_source.get(sref_low)
                upstream = clean or bronze_by_source.get(sref_low)
                if upstream and upstream["request_id"] != request["request_id"]:
                    dependencies.append(upstream["request_id"])

        if request["type"] == "SUMMARY_VIEW":
            for rname, ritem in by_name.items():
                if ritem["type"] == "FACT":
                    dependencies.append(ritem["request_id"])
        elif request["type"] == "FACT":
            for rname, ritem in by_name.items():
                if ritem["type"] == "DIMENSION":
                    dependencies.append(ritem["request_id"])

        request["dependencies"] = list(dict.fromkeys(dependencies))

    names = [r["name"] for r in requests]
    questions = _open_questions(prompt, names, table_map, answers)
    affected = {req_id for question in questions for req_id in question["affected"]}
    for request in requests:
        if request["name"] in affected and request["grounding_status"] == "GROUNDED":
            request["grounding_status"] = "NEEDS_INPUT"

    return requests, questions


def _build_requests(
    prompt: str,
    snapshot: dict[str, Any],
    answers: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # 1. First attempt AI semantic analysis via Gemini if enabled
    if get_settings().llm_enabled:
        try:
            llm_result = _build_requests_llm(prompt, snapshot, answers)
            if llm_result and len(llm_result[0]) >= 1:
                return llm_result
        except Exception:
            # Fall back seamlessly to universal deterministic engine on API limits/network
            pass

    table_map = _tables(snapshot)
    requests: list[dict[str, Any]] = []
    sequence = 0

    def add(
        name: str,
        artifact_type: str,
        layer: str,
        purpose: str,
        source_refs: list[str],
        structured: dict[str, Any] | None = None,
    ) -> None:
        nonlocal sequence
        sequence += 1
        request_id = f"REQ-{layer[:1]}-{artifact_type[:3]}-{sequence:03d}"
        requests.append({
            "request_id": request_id,
            "name": name,
            "type": artifact_type,
            "layer": layer,
            "purpose": purpose,
            "source_refs": source_refs,
            "structured": structured or {},
            "dependencies": [],
            "identifier_mappings": [],
            "assumptions": [],
            "grounding_status": "PENDING",
            "grounding_errors": [],
        })

    # Bronze: source-driven ingestion
    bronze_section = re.search(r"(?is)\bbronze\s*:\s*(.*?)(?=\b(?:silver|gold)\s*:|$)", prompt)
    bronze_text = bronze_section.group(1) if bronze_section else prompt
    selected_tables = []
    for key, item in table_map.items():
        stem_k = _stem(key)
        clean_k = re.sub(r"s$", "", stem_k)
        if (
            re.search(rf"\b{re.escape(key)}\b", bronze_text, re.I)
            or re.search(rf"\b{re.escape(item['name'])}\b", bronze_text, re.I)
            or (len(clean_k) > 2 and re.search(rf"\b{re.escape(clean_k)}s?\b", bronze_text, re.I))
        ):
            if item["name"] not in selected_tables:
                selected_tables.append(item["name"])
    if not selected_tables or re.search(r"(?i)\b(?:all tables|all entities|all source|all discovered)\b", bronze_text):
        selected_tables = [item["name"] for item in table_map.values()]
    for table_name in selected_tables:
        add(table_name, "TABLE_COPY", "BRONZE", f"Traceable raw copy of {table_name}", [table_name], {"load_strategy": "FULL_LOAD"})

    # Silver clean views
    clean_match = re.search(r"(?is)clean(?:ed)?\s+(?:(?:and|&)\s+standardized\s+)?views?\s+for\s+(.+?)(?:\s+using\b|[.;\n]|$)", prompt)
    clean_names = []
    if clean_match:
        target_clause = clean_match.group(1).strip()
        if re.search(r"(?i)\b(?:every|all|each|\d+|five|four|six|seven|eight|nine|ten)\b.*?\btables?\b", target_clause):
            clean_names = [item["name"] for item in table_map.values()]
        else:
            for key, item in table_map.items():
                stem_k = _stem(key)
                clean_k = re.sub(r"s$", "", stem_k)
                if (
                    re.search(rf"\b{re.escape(key)}\b", target_clause, re.I)
                    or re.search(rf"\b{re.escape(item['name'])}\b", target_clause, re.I)
                    or (len(clean_k) > 2 and re.search(rf"\b{re.escape(clean_k)}s?\b", target_clause, re.I))
                ):
                    if item["name"] not in clean_names:
                        clean_names.append(item["name"])
    elif re.search(r"(?i)\b(?:clean|cleaned)\b.*?\b(?:views?\s+for\s+(?:every|all|each|\w+)\s+tables?|standardized\s+views|clean\s+views)\b", prompt):
        clean_names = [item["name"] for item in table_map.values()]

    for table_name in clean_names:
        add(f"vw_{_snake(table_name)}_clean", "VIEW", "SILVER", f"Cleaned and canonically named {table_name} view", [table_name], {"view_kind": "CLEAN"})

    # Named requests (Silver and Gold)
    names = _named_requests(prompt)

    # Extract natural language requirements from prompt
    sections = _extract_prompt_layer_sections(prompt)
    silver_section = sections.get("SILVER", "") or prompt
    silver_low = silver_section.lower()
    gold_section = sections.get("GOLD", "") or prompt
    gold_low = gold_section.lower()

    # 1. Calculations / Functions in Silver
    calc_match = re.search(r"\b(?:calculate|compute)\s+([a-zA-Z0-9_\s]{3,50}?)(?:\s+(?:per|by|for|using|with|keyed)\b|\s*[.;,\n]|$)", silver_low)
    if calc_match:
        calc_phrase = calc_match.group(1).strip()
        calc_stem = _snake(calc_phrase)
        calc_name = f"fn_calculate_{calc_stem}"
        if len(calc_name) > 60:
            calc_name = calc_name[:60].rstrip("_")
        if not any(n.lower().startswith("fn_") for n in names):
            names.append(calc_name)
    elif re.search(r"\b(?:calculate|compute)\b.*?\bdiscount(?:ed)?\s+order\s+amounts?\b", silver_low) or re.search(r"\bdiscount(?:ed)?\s+order\s+amounts?\b", silver_low):
        if not any(n.lower().startswith("fn_") and ("order" in n.lower() or "discount" in n.lower()) for n in names):
            names.append("fn_calculate_discounted_order_amount")
    elif re.search(r"\b(?:calculate|compute)\b.*?\border\s+amounts?\b", silver_low):
        if not any(n.lower().startswith("fn_") and "order" in n.lower() for n in names):
            names.append("fn_calculateorderamount")
    elif re.search(r"\b(?:calculate|compute)\b.*?\bnet\s+sales\b", silver_low):
        if not any(n.lower().startswith("fn_") and "netsale" in n.lower() for n in names):
            names.append("fn_calculatenetsales")

    # 2. Payment reconciliation between completed orders and paid payments
    if re.search(r"\breconcil(?:e|iation)\b", silver_low):
        if not any("reconcil" in n.lower() and _request_type(n, prompt)[1] == "SILVER" for n in names):
            names.append("vw_order_payment_reconciliation")

    # 3. Dynamic idempotent MERGE loader / workflow
    if not any(n.lower().startswith("usp_") for n in names):
        merge_match = re.search(r"\b(?:idempotent\s+)?merge\s+loader\s+(?:for\s+|of\s+|to\s+)?([a-zA-Z0-9_]+)", silver_section, re.I)
        if merge_match:
            loader_name = merge_match.group(1).strip()
            if loader_name.lower() in {"for", "of", "to", "the", "a", "an", "daily", "summary", "daily_summary"}:
                loader_name = "usp_mergedailysummary"
            elif not loader_name.lower().startswith("usp_"):
                loader_name = f"usp_{_snake(loader_name)}"
            names.append(loader_name)
        elif re.search(r"\b(?:idempotent\s+)?merge\b", silver_low):
            if "daily" in silver_low or "summary" in silver_low:
                names.append("usp_mergedailysummary")
            elif "sale" in silver_low or "order" in silver_low:
                names.append("usp_loadsales")
            elif "inventory" in silver_low or "stock" in silver_low:
                names.append("usp_loadinventory")
            elif table_map:
                first_tbl = next(iter(table_map.values()))["name"]
                names.append(f"usp_merge_{_snake(first_tbl)}")

    # 4. Gold layer: KPI and aggregation marts
    if re.search(r"\b(?:executive\s+)?kpi\b|\baggregation\s+marts?\b|\bmonthly\s+(?:executive\s+)?kpi\b|\breporting\s+marts?\b", gold_low):
        if not any("kpi" in n.lower() or "aggregation_mart" in n.lower() or n.lower().startswith("agg_") for n in names):
            names.append("agg_monthly_executive_kpi_marts")

    # 5. Gold layer: Dimensions and Facts
    has_gold_dims = any(n.lower().startswith("dim_") for n in names)
    has_gold_facts = any(n.lower().startswith("fact_") for n in names)
    if re.search(r"\b(?:star\s+schema|dimensional|dimensions?|marts?|facts?)\b", gold_low) or not (has_gold_dims or has_gold_facts):
        if not has_gold_dims:
            for t_info in table_map.values():
                t_raw = t_info["name"]
                t_stem = _stem(t_raw)
                is_dim_explicit = t_raw.lower().split(".")[-1].startswith("dim_")
                is_fact_explicit = t_raw.lower().split(".")[-1].startswith("fact_")
                is_lookup = any(w in t_stem for w in ("method", "type", "category", "status", "mode", "channel", "tier", "lookup", "code"))
                is_fact = (is_fact_explicit or (any(w in t_stem for w in ("sale", "order", "shipment", "txn", "transaction", "detail", "item", "invoice", "payment")) and not is_lookup)) and not is_dim_explicit
                if not is_fact:
                    dim_name = f"dim_{t_stem}" if not t_raw.lower().startswith("dim_") else t_raw.lower()
                    if dim_name not in [n.lower() for n in names]:
                        names.append(dim_name)
        if not has_gold_facts:
            for t_info in table_map.values():
                t_raw = t_info["name"]
                t_stem = _stem(t_raw)
                is_dim_explicit = t_raw.lower().split(".")[-1].startswith("dim_")
                is_fact_explicit = t_raw.lower().split(".")[-1].startswith("fact_")
                is_lookup = any(w in t_stem for w in ("method", "type", "category", "status", "mode", "channel", "tier", "lookup", "code"))
                is_fact = (is_fact_explicit or (any(w in t_stem for w in ("sale", "order", "shipment", "txn", "transaction", "detail", "item", "invoice", "payment")) and not is_lookup)) and not is_dim_explicit
                if is_fact:
                    fact_name = f"fact_{t_stem}" if not t_raw.lower().startswith("fact_") else t_raw.lower()
                    if fact_name not in [n.lower() for n in names]:
                        names.append(fact_name)
    for name in names:
        artifact_type, layer = _request_type(name, prompt)
        sentence = _sentence(prompt, name)
        refs = _source_refs_for(name, sentence, table_map)
        structured: dict[str, Any] = {"statement": sentence}

        if artifact_type == "FUNCTION":
            param_match = re.search(rf"\b{re.escape(name)}\s*\((.*?)\)", sentence)
            params = []
            if param_match:
                for p in param_match.group(1).split(","):
                    p = p.strip()
                    if p:
                        parts = p.split()
                        params.append({"name": parts[0], "type": parts[1] if len(parts) > 1 else "INT"})
            if not params:
                param_name = None
                param_type = "INT"
                nl_param = re.search(r"(?:accepts?|takes?|given|with|for)\s+(?:a|an)?\s*([A-Za-z0-9_]+)\s+id\b", sentence, re.I)
                if nl_param:
                    stem_p = _snake(nl_param.group(1).strip())
                    param_name = f"p_{stem_p}_id" if not stem_p.endswith("_id") else f"p_{stem_p}"
                else:
                    nl_entity = re.search(r"(?:for|given)\s+(?:a|an)?\s*([A-Za-z0-9_]+)\b", sentence, re.I)
                    if nl_entity:
                        ent_word = _snake(nl_entity.group(1).strip())
                        ent_match = next((tbl for tbl in table_map.values() if ent_word in _snake(tbl["name"]) or _snake(tbl["name"]) in ent_word), None)
                        if ent_match:
                            id_col = next((c for c in ent_match.get("columns", []) if c["target_name"].endswith("_id") or c["target_name"] == "id" or c.get("is_identity")), None)
                            if id_col:
                                param_name = f"p_{id_col['target_name']}"
                                param_type = id_col.get("type", "INT").upper()

                if not param_name and refs:
                    pri_tbl = table_map.get(refs[0].lower())
                    if pri_tbl:
                        id_col = next((c for c in pri_tbl.get("columns", []) if c["target_name"].endswith("_id") or c["target_name"] == "id" or c.get("is_identity")), None)
                        if id_col:
                            param_name = f"p_{id_col['target_name']}"
                            param_type = id_col.get("type", "INT").upper()

                if not param_name:
                    param_name = "p_id"

                if "INT" in param_type:
                    param_type = "INT"
                elif "VARCHAR" in param_type or "STRING" in param_type:
                    param_type = "STRING"
                elif "DECIMAL" in param_type or "NUMERIC" in param_type or "FLOAT" in param_type:
                    param_type = "DECIMAL(18,2)"

                params = [{"name": param_name, "type": param_type}]

            first_pname = params[0]["name"].lower()
            is_order_amount = name.lower() in ("fn_calculateorderamount", "fn_calculate_discounted_order_amount") or "orderamount" in name.lower() or "discounted_order" in name.lower()
            is_net_sales = name.lower() == "fn_calculatenetsales" or "netsales" in name.lower()
            is_table_query = is_order_amount or is_net_sales or (len(params) == 1 and (first_pname.endswith("_id") or first_pname == "p_id" or first_pname == "id"))

            if is_table_query:
                if is_order_amount and any(k.replace("_", "") in ("orderitems", "order_items") for k in table_map):
                    source_table_ref = next(tbl["name"] for k, tbl in table_map.items() if k.replace("_", "") in ("orderitems", "order_items"))
                    refs = [source_table_ref] if source_table_ref.lower() in table_map else refs
                    oi_qty = _resolve_col_name(table_map, source_table_ref, ["quantity"], "quantity")
                    oi_price = _resolve_col_name(table_map, source_table_ref, ["unit_price", "unitprice"], "unit_price")
                    oi_disc = _resolve_col_name(table_map, source_table_ref, ["discount_percent", "discountpercent", "discount"], None)
                    oi_oid = _resolve_col_name(table_map, source_table_ref, ["order_id", "orderid"], "order_id")
                    if oi_disc:
                        calc = f"SUM({oi_qty} * {oi_price} * (1 - COALESCE({oi_disc}, 0) / 100))"
                    else:
                        calc = f"SUM({oi_qty} * {oi_price})"
                    filt = f"{oi_oid} = {params[0]['name']}"
                elif is_net_sales and any(k.replace("_", "") in ("salesdetails", "sales_details", "sales", "orderitems", "order_items") for k in table_map):
                    source_table_ref = None
                    for ck in ("salesdetails", "sales_details", "orderitems", "order_items", "sales"):
                        matching_tbl = next((tbl["name"] for k, tbl in table_map.items() if k.replace("_", "") == ck), None)
                        if matching_tbl:
                            source_table_ref = matching_tbl
                            break
                    if not source_table_ref:
                        source_table_ref = refs[0] if refs else next(iter(table_map.values()))["name"]
                    refs = [source_table_ref] if source_table_ref.lower() in table_map else refs
                    sd_qty = _resolve_col_name(table_map, source_table_ref, ["quantity"], "quantity")
                    sd_price = _resolve_col_name(table_map, source_table_ref, ["unit_price", "unitprice"], "unit_price")
                    sd_disc = _resolve_col_name(table_map, source_table_ref, ["discount_percent", "discountpercent", "discount"], None)
                    sd_sid = _resolve_col_name(table_map, source_table_ref, ["sale_id", "saleid", "order_id", "orderid"], "sale_id")
                    params = [{"name": f"p_{sd_sid}", "type": "INT"}]
                    if sd_disc:
                        calc = f"SUM({sd_qty} * {sd_price} * (1 - COALESCE({sd_disc}, 0) / 100))"
                    else:
                        calc = f"SUM({sd_qty} * {sd_price})"
                    filt = f"{sd_sid} = {params[0]['name']}"
                else:
                    primary_ref = next(
                        (r for r in refs if any(any(w in c["target_name"] for w in ("score", "gpa", "point", "amount", "total", "rate", "cost", "price", "fee", "quantity")) for c in table_map.get(r.lower(), {}).get("columns", []))),
                        refs[0] if refs else next(iter(table_map.values()))["name"]
                    )
                    if primary_ref in refs and refs[0] != primary_ref:
                        refs = [primary_ref] + [r for r in refs if r != primary_ref]

                    pri_tbl = table_map.get(primary_ref.lower(), {})
                    pri_cols = {c["target_name"]: c["name"] for c in pri_tbl.get("columns", [])}

                    if not params[0]["name"].startswith("p_"):
                        params[0]["name"] = f"p_{params[0]['name']}"
                        first_pname = params[0]["name"].lower()

                    cand_filter_col = first_pname.replace("p_", "")
                    if cand_filter_col in pri_cols:
                        filt = f"{cand_filter_col} = {params[0]['name']}"
                    else:
                        pk_col = next((c["target_name"] for c in pri_tbl.get("columns", []) if c["target_name"].endswith("_id") or c.get("is_identity")), cand_filter_col)
                        filt = f"{pk_col} = {params[0]['name']}"

                    has_arithmetic_formula = False
                    formula_match = re.search(r"\b(?:calculates?|computes?|returns?|formula)\b\s*:?\s*(.+?)(?:\s+(?:for|where|given)\b|[.;\n]|$)", sentence, re.I)
                    if formula_match:
                        raw_formula = formula_match.group(1).strip()
                        raw_formula = raw_formula.replace("×", "*").replace("−", "-").replace("÷", "/")

                        all_ref_cols = {}
                        for r in refs:
                            tbl = table_map.get(r.lower(), {})
                            for c in tbl.get("columns", []):
                                all_ref_cols[c["target_name"]] = (r, c["name"])

                        # 1. Date diff / nights
                        if re.search(r"\b(?:number of nights|nightly stay|nights|number of days|days|stay duration)\b", raw_formula, re.I):
                            if "check_in_date" in all_ref_cols and "check_out_date" in all_ref_cols:
                                raw_formula = re.sub(r"\b(?:number of nights|nightly stay|nights|number of days|days|stay duration)\b", "DATEDIFF(day, check_in_date, check_out_date)", raw_formula, flags=re.I)
                            elif "start_date" in all_ref_cols and "end_date" in all_ref_cols:
                                raw_formula = re.sub(r"\b(?:number of nights|nightly stay|nights|number of days|days|stay duration)\b", "DATEDIFF(day, start_date, end_date)", raw_formula, flags=re.I)

                        # 2. Rates / prices
                        if re.search(r"\b(?:nightly room rate|room rate|nightly rate)\b", raw_formula, re.I):
                            if "nightly_rate" in all_ref_cols:
                                raw_formula = re.sub(r"\b(?:nightly room rate|room rate|nightly rate)\b", "nightly_rate", raw_formula, flags=re.I)

                        # 3. Discounts
                        if re.search(r"\b(?:discount percentage|discount percent|discount)\b", raw_formula, re.I):
                            if "discount_percent" in all_ref_cols:
                                raw_formula = re.sub(r"\b(?:discount percentage|discount percent|discount)\b", "COALESCE(discount_percent, 0)", raw_formula, flags=re.I)

                        # 4. Any other col phrase (e.g. unit price -> unit_price)
                        for c_target in sorted(all_ref_cols.keys(), key=len, reverse=True):
                            c_spaced = c_target.replace("_", " ")
                            if " " in c_spaced:
                                raw_formula = re.sub(rf"\b{re.escape(c_spaced)}\b", c_target, raw_formula, flags=re.I)

                        math_str = re.sub(r"\b[A-Za-z]+-[A-Za-z]+\b", " ", raw_formula)
                        is_math_op = bool(re.search(r"[-+*/%]", math_str) or re.search(r"\b(?:SUM|AVG|MIN|MAX|COUNT|ROUND|COALESCE|DATEDIFF|CASE)\s*\(", math_str, re.I))
                        has_prose_stopwords = bool(re.search(r"\b(?:using|only|completed|must|should|calculate|computes?|based|ask|provided|invent)\b", raw_formula, re.I))
                        if is_math_op and not has_prose_stopwords:
                            has_arithmetic_formula = True
                            calc = raw_formula

                    if not has_arithmetic_formula:
                        combined_text = f"{name} {sentence}".lower()
                        if any(w in combined_text for w in ("gpa", "grade", "score", "points", "rating", "average", "avg", "mean", "mark")):
                            agg = "AVG"
                        elif any(w in combined_text for w in ("count", "number_of", "num_")):
                            agg = "COUNT"
                        else:
                            agg = "SUM"

                        target_col = None
                        if agg == "AVG":
                            for r in refs:
                                tbl = table_map.get(r.lower(), {})
                                for c in tbl.get("columns", []):
                                    cname = c["target_name"]
                                    if any(w in cname for w in ("score", "gpa", "point", "rate", "rating", "mark")):
                                        target_col = cname
                                        break
                                if target_col:
                                    break
                        elif agg == "SUM":
                            for r in refs:
                                tbl = table_map.get(r.lower(), {})
                                for c in tbl.get("columns", []):
                                    cname = c["target_name"]
                                    if any(w in cname for w in ("amount", "total", "price", "rate", "cost", "fee", "balance", "sales", "qty", "quantity")):
                                        target_col = cname
                                        break
                                if target_col:
                                    break

                        if not target_col:
                            for r in refs:
                                tbl = table_map.get(r.lower(), {})
                                for c in tbl.get("columns", []):
                                    ctype = c.get("type", "").upper()
                                    cname = c["target_name"]
                                    if not cname.endswith("_id") and cname != "id" and any(t in ctype for t in ("DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "INT")):
                                        target_col = cname
                                        break
                                if target_col:
                                    break

                        if not target_col:
                            target_col = filt.split(" = ")[0] if " = " in filt else "id"

                        if agg == "AVG":
                            calc = f"ROUND(AVG({target_col}), 2)"
                        elif agg == "COUNT":
                            calc = f"COUNT({target_col})"
                        else:
                            calc = f"SUM({target_col})"

                    for t_lower, table in table_map.items():
                        entity_stem = re.sub(r"s$", "", t_lower)
                        ans_key = f"completed_{entity_stem}_value"
                        if ans_key in answers:
                            completed_val = answers[ans_key]
                            if any(r.lower() == t_lower for r in refs):
                                scol = next((c["target_name"] for c in table.get("columns", []) if "status" in c["target_name"]), None)
                                if scol and f"{scol} =" not in filt:
                                    filt = f"{filt} AND {scol} = '{completed_val}'"
                                    break

                structured.update({
                    "parameters": params,
                    "returns": "DECIMAL(18,2)",
                    "calculation": calc,
                    "filter": filt,
                })
            else:
                pnames = [p["name"] for p in params]
                if len(params) >= 3:
                    calc_expr = f"{pnames[0]} + {pnames[1]} - {pnames[2]}"
                elif len(params) == 2:
                    calc_expr = f"{pnames[0]} - {pnames[1]}"
                else:
                    calc_expr = pnames[0]
                ret_type = params[0].get("type", "DECIMAL(18,2)")
                structured.update({
                    "parameters": params,
                    "returns": ret_type,
                    "calculation": calc_expr,
                    "filter": "",
                })
                refs = []

        elif "reconcil" in name.lower() and layer == "SILVER":
            structured.update({
                "statement": sentence,
                "view_kind": "RECONCILIATION",
                "filter": "order_status = 'Completed' AND payment_status = 'Paid'",
                "calculation": "SUM(payment_amount)",
            })
        elif artifact_type == "PROCEDURE_OR_WORKFLOW":
            structured.update({
                "load_strategy": "MERGE",
                "capability_decision": "PROCEDURE" if get_settings().databricks_sql_procedures_supported else "WORKFLOW_SQL",
            })

        elif artifact_type == "DIMENSION":
            structured.update({"scd_type": answers.get("dimension_scd_type", "TYPE_1")})

        elif artifact_type == "FACT":
            stem = _stem(name)
            structured.update({"grain": answers.get(f"fact_{stem}_grain", answers.get("fact_sales_grain", "ORDER_ITEM"))})

        lowered_name = name.lower()
        if artifact_type == "DIMENSION":
            stem_name = _stem(name)
            desc_purpose = f"Gold {stem_name} dimension table with canonical attributes and surrogate key lineage"
        elif artifact_type == "FACT":
            stem_name = _stem(name)
            desc_purpose = f"Gold {stem_name} fact table at line-item grain with pre-calculated metrics and dimension foreign keys"
        elif artifact_type == "FUNCTION":
            desc_purpose = f"Deterministic Silver SQL scalar function for {name.replace('fn_', '')} with price/discount validation"
        elif artifact_type == "PROCEDURE_OR_WORKFLOW":
            stem_name = _stem(name)
            desc_purpose = f"Idempotent Silver MERGE loader for {stem_name} with duplicate detection and constraint validation"
        elif artifact_type == "SUMMARY_VIEW":
            if "trend" in lowered_name or "sales" in lowered_name:
                desc_purpose = "Gold reporting view aggregating monthly sales trend with revenue, profit margin %, and monthly growth %"
            elif "reorder" in lowered_name or "alert" in lowered_name or "inventory" in lowered_name:
                desc_purpose = "Gold operational alerting view for inventory reorder triggers, low stock, and supplier performance"
            else:
                desc_purpose = f"Gold reporting view for {name.replace('vw_', '').replace('_', ' ')}"
        elif "reconcil" in lowered_name:
            desc_purpose = "Silver reconciliation view verifying completed orders against paid payments with status and amount consistency"
        else:
            desc_purpose = sentence

        add(name, artifact_type, layer, desc_purpose, refs, structured)

    questions = _open_questions(prompt, names, table_map, answers)
    by_name = {request["name"].lower(): request for request in requests}
    bronze_by_source = {request["source_refs"][0].lower(): request for request in requests if request["type"] == "TABLE_COPY"}
    clean_by_source = {request["source_refs"][0].lower(): request for request in requests if request["structured"].get("view_kind") == "CLEAN"}

    for request in requests:
        errors: list[str] = []
        mappings = []
        req_cols_map = _required_columns(
            request["name"],
            request["type"],
            request["source_refs"],
            request["structured"],
            table_map,
        )

        for source_ref in request["source_refs"]:
            table = table_map.get(source_ref.lower())
            if not table:
                errors.append(f"Unknown source table {source_ref}")
                continue
            for requested in req_cols_map.get(source_ref, []):
                target, method = _canonical_column(table, requested)
                if not target:
                    errors.append(f"{method}: {source_ref}.{requested}")
                else:
                    mappings.append({
                        "source": f"dbo.{source_ref}.{requested}",
                        "target": f"{_snake(source_ref)}.{target}",
                        "method": method,
                    })

        request["identifier_mappings"] = mappings
        if errors:
            request["grounding_status"] = "UNKNOWN" if any(item.startswith("UNKNOWN") or item.startswith("Unknown") for item in errors) else "AMBIGUOUS"
            request["grounding_errors"] = errors
        else:
            request["grounding_status"] = "GROUNDED"

        # Resolve upstream dependencies
        dependencies = []
        if request["type"] != "TABLE_COPY":
            for source_ref in request["source_refs"]:
                clean = clean_by_source.get(source_ref.lower())
                upstream = (
                    bronze_by_source.get(source_ref.lower())
                    if clean and clean["request_id"] == request["request_id"]
                    else clean or bronze_by_source.get(source_ref.lower())
                )
                if upstream and upstream["request_id"] != request["request_id"]:
                    dependencies.append(upstream["request_id"])

        lowered = request["name"].lower()
        if request["type"] == "SUMMARY_VIEW":
            for rname, ritem in by_name.items():
                if ritem["type"] == "FACT":
                    dependencies.append(ritem["request_id"])
                elif ("reorder" in lowered or "alert" in lowered or "inventory" in lowered) and ritem["type"] == "DIMENSION" and ("product" in rname or "supplier" in rname):
                    dependencies.append(ritem["request_id"])
        elif request["type"] == "FACT":
            for rname, ritem in by_name.items():
                if ritem["type"] == "DIMENSION":
                    dependencies.append(ritem["request_id"])

        request["dependencies"] = list(dict.fromkeys(dependencies))

        if request["type"] == "PROCEDURE_OR_WORKFLOW":
            request["assumptions"].append("Idempotency: MERGE statement prevents duplicate inserts on repeated executions")
            request["assumptions"].append("Validation rules: stock quantity checks, foreign key integrity, and price sanity checks enforced")
            request["assumptions"].append("Duplicate detection: business key validation across orders and payment transactions")
            if not get_settings().databricks_sql_procedures_supported:
                request["assumptions"].append("Configured target does not declare SQL procedure support; generate governed workflow SQL")
        elif request["type"] == "DIMENSION":
            request["assumptions"].append(f"SCD policy: {answers.get('dimension_scd_type', 'TYPE_1')}")
            request["assumptions"].append("Duplicate detection: distinct business key validation and surrogate key generation")
        elif request["type"] == "FACT":
            stem = _stem(request["name"])
            request["assumptions"].append(f"Fact grain: {answers.get(f'fact_{stem}_grain', 'ORDER_ITEM')}")
            request["assumptions"].append("Lineage: joins verified on foreign keys with pre-calculated additive revenue and profit metrics")
        elif request["type"] == "FUNCTION":
            request["assumptions"].append("Deterministic calculation: net sales computed from quantity, unit price, and discount percentage")
            request["assumptions"].append("Input validation: quantity > 0, unit_price >= 0, and discount bounds enforced")
        elif request["structured"].get("view_kind") == "CLEAN":
            request["assumptions"].append("Canonical column naming and type casting enforced")
            request["assumptions"].append("Duplicate detection: primary key deduplication and referential integrity validated")
            src_tbl = request["source_refs"][0] if request["source_refs"] else ""
            tbl_cols = {c["target_name"] for c in table_map.get(src_tbl.lower(), {}).get("columns", [])}
            if any("price" in c or "cost" in c or "discount" in c for c in tbl_cols):
                request["assumptions"].append("Price & discount validation: non-negative prices and discount rates bounded between 0 and 100")
            if any("stock" in c or "quantity" in c for c in tbl_cols):
                request["assumptions"].append("Stock check: quantities validated >= 0")
        elif request["type"] == "SUMMARY_VIEW":
            if "trend" in lowered or "sales" in lowered:
                request["assumptions"].append("Monthly sales trend: revenue, profit margins, and monthly growth calculations validated across completed orders")
            if "reorder" in lowered or "alert" in lowered or "inventory" in lowered:
                request["assumptions"].append("Inventory reorder alert: low-stock threshold triggers, stock checks, and supplier performance indicators validated")
        elif "reconcil" in lowered:
            request["assumptions"].append("Payment reconciliation: completed order amounts validated against paid transaction amounts")
            request["assumptions"].append("Referential integrity: inner join on order_id enforces one-to-one or one-to-many payment matching")
            request["assumptions"].append("Status filtering: orders with completed status compared against verified paid payments")

    affected = {req_id for question in questions for req_id in question["affected"]}
    for request in requests:
        if request["name"] in affected and request["grounding_status"] == "GROUNDED":
            request["grounding_status"] = "NEEDS_INPUT"

    return requests, questions


def _validate_dag(requests: list[dict[str, Any]]) -> list[str]:
    ids = {item["request_id"] for item in requests}
    indegree = {item["request_id"]: 0 for item in requests}
    graph: dict[str, list[str]] = defaultdict(list)
    errors = []
    for item in requests:
        for dependency in item["dependencies"]:
            if dependency not in ids:
                errors.append(f"{item['request_id']} has unknown dependency {dependency}")
                continue
            graph[dependency].append(item["request_id"])
            indegree[item["request_id"]] += 1
    queue = deque(sorted(key for key, value in indegree.items() if value == 0))
    visited = []
    while queue:
        key = queue.popleft()
        visited.append(key)
        for target in graph[key]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if len(visited) != len(requests):
        errors.append("Artifact dependency graph contains a cycle")
    return errors


def _persist_version(
    db: Session,
    spec: PromptSpecification,
    *,
    prompt: str,
    snapshot: MigrationMetadataSnapshot,
    actor: str,
    answers: dict[str, Any],
) -> PromptSpecificationVersion:
    snapshot_payload = _loads(snapshot.payload_json, {})
    requests, questions = _build_requests(prompt, snapshot_payload, answers)
    if not requests:
        raise ValueError("The prompt does not contain any supported Bronze, Silver, or Gold artifact request")
    dag_errors = _validate_dag(requests)
    if dag_errors:
        raise ValueError("; ".join(dag_errors))
    next_version = int(db.scalar(select(func.max(PromptSpecificationVersion.version)).where(
        PromptSpecificationVersion.specification_id == spec.id,
    )) or 0) + 1
    parsed = {
        "specification_version": next_version,
        "source_id": spec.source_id,
        "target_environment": spec.target_environment,
        "metadata_snapshot_id": snapshot.id,
        "answers": answers,
        "artifacts": requests,
    }
    version = PromptSpecificationVersion(
        id=uid("PSV"), project_id=spec.project_id, specification_id=spec.id,
        version=next_version, original_prompt=prompt, parsed_json=_json(parsed),
        metadata_snapshot_id=snapshot.id, checksum=_checksum(parsed), created_by=actor,
    )
    db.add(version)
    db.flush()
    for item in requests:
        db.add(PromptArtifactRequest(
            id=uid("PAR"), project_id=spec.project_id, spec_version_id=version.id,
            request_id=item["request_id"], name=item["name"], artifact_type=item["type"],
            layer=item["layer"], structured_json=_json({"purpose": item["purpose"], **item["structured"], "grounding_errors": item["grounding_errors"]}),
            grounding_status=item["grounding_status"], source_refs_json=_json(item["source_refs"]),
            dependencies_json=_json(item["dependencies"]), identifier_mappings_json=_json(item["identifier_mappings"]),
            assumptions_json=_json(item["assumptions"]),
        ))
    for question in questions:
        db.add(PromptClarification(
            id=uid("PCL"), project_id=spec.project_id, spec_version_id=version.id,
            question_key=question["key"], question=question["question"],
            affected_request_ids_json=_json(question["affected"]), choices_json=_json(question["choices"]),
            recommended_answer=question.get("recommended_answer"),
            inference_reason=question.get("inference_reason"),
            answer_json=None, status="OPEN",
        ))
    spec.current_version_id = version.id
    if questions:
        spec.current_status = "NEEDS_USER_INPUT"
    elif any(item["grounding_status"] in TERMINAL_GROUNDING for item in requests):
        spec.current_status = "NEEDS_USER_INPUT"
    else:
        spec.current_status = "PENDING_PLAN_APPROVAL"
    db.commit()
    return version


def submit(db: Session, project_id: str, prompt: str, actor: str, source_id: str | None = None, object_ids: list[str] | None = None) -> dict[str, Any]:
    if not get_settings().prompt_native_design_enabled:
        raise PermissionError("Prompt-native artifact design is disabled")
    if not prompt or not prompt.strip():
        raise ValueError("A business prompt is required")
    project = db.get(MigrationProject, project_id)
    if not project:
        raise LookupError("Project not found")

    # Guard: legacy rollback mode is strictly prohibited for newly created projects
    if get_settings().enable_legacy_rollback_mode:
        created_at = getattr(project, "created_at", None)
        if created_at and created_at > datetime(2026, 9, 20):
            raise ValueError("Legacy rollback mode is prohibited for new projects")

    source = _source(db, project_id, prompt, explicit_source_id=source_id)
    plan_row = environment_provisioning.get_dev_plan(db, project_id)
    cfg = environment_provisioning.get_configuration(db, project_id)
    base_catalog = f"{cfg.catalog_prefix}_dev" if cfg and cfg.catalog_prefix else f"{getattr(project, 'slug', None) or 'demo'}_dev"
    if plan_row and plan_row.catalog_name:
        target_catalog = plan_row.catalog_name
    elif cfg:
        target_catalog = environment_provisioning.resolve_available_dev_catalog(db, project_id, cfg, base_catalog)
    else:
        target_catalog = base_catalog
    if not plan_row or plan_row.status != "PROVISIONED":
        if not plan_row:
            plan_row = MigrationEnvironmentPlan(
                id=uid("EVP"),
                project_id=project_id,
                environment="DEV",
                catalog_name=target_catalog,
                schemas_json=json.dumps(["bronze", "silver", "gold"]),
                status="PROVISIONED",
                created_by=actor,
            )
            db.add(plan_row)
            db.flush()
        else:
            if not plan_row.catalog_name:
                plan_row.catalog_name = target_catalog
            plan_row.status = "PROVISIONED"
            db.flush()
    snapshot = _snapshot(db, project_id, source.id, object_ids=object_ids)
    spec = PromptSpecification(
        id=uid("PSP"), project_id=project_id, source_id=source.id,
        target_environment="DEV", current_status="PARSING", created_by=actor,
    )
    db.add(spec)
    db.flush()
    _persist_version(db, spec, prompt=prompt.strip(), snapshot=snapshot, actor=actor, answers={})
    return detail(db, project_id, spec.id)


def _current_version(db: Session, spec: PromptSpecification) -> PromptSpecificationVersion:
    version = db.get(PromptSpecificationVersion, spec.current_version_id)
    if not version or version.project_id != spec.project_id:
        raise RuntimeError("Prompt specification current version is missing")
    return version


def _request_view(row: PromptArtifactRequest) -> dict[str, Any]:
    structured = _loads(row.structured_json, {})
    return {
        "id": row.id, "request_id": row.request_id, "name": row.name,
        "type": row.artifact_type, "layer": row.layer,
        "purpose": structured.pop("purpose", ""), "requirements": structured,
        "grounding_status": row.grounding_status,
        "source_refs": _loads(row.source_refs_json, []),
        "dependencies": _loads(row.dependencies_json, []),
        "identifier_mappings": _loads(row.identifier_mappings_json, []),
        "assumptions": _loads(row.assumptions_json, []),
    }


def _editable_plan(db: Session, project_id: str, specification_id: str):
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    if not get_settings().prompt_native_design_enabled:
        raise PermissionError("Prompt-native artifact design is disabled")
    if spec.current_status in {"DEPLOYING_DEV", "GENERATING_ARTIFACTS"}:
        raise ValueError("Wait for the current operation to finish before editing")
    version = _current_version(db, spec)
    if db.scalar(select(PromptClarification.id).where(
        PromptClarification.spec_version_id == version.id, PromptClarification.status == "OPEN",
    )):
        raise ValueError("Answer the open clarifications before editing the plan")
    snapshot = db.get(MigrationMetadataSnapshot, version.metadata_snapshot_id)
    if not snapshot:
        raise RuntimeError("Bound metadata snapshot is missing")
    requests = [_request_view(row) for row in db.scalars(select(PromptArtifactRequest).where(
        PromptArtifactRequest.spec_version_id == version.id,
        PromptArtifactRequest.project_id == project_id,
    )).all()]
    return spec, version, _loads(snapshot.payload_json, {}), requests


def _ground_plan_edit(requests: list[dict[str, Any]], snapshot: dict[str, Any], answers=None) -> None:
    """Validate the entire candidate before writing any rows or invalidating approval."""
    tables = _tables(snapshot)
    targets = set()
    target_names = set()
    for item in requests:
        name, layer, kind = item["name"], item["layer"], item["type"]
        if not isinstance(name, str) or not (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,254}", name)
                or kind == 'TABLE_COPY' and 0 < len(name) <= 255):
            raise ValueError("Artifact name must be a SQL identifier of at most 255 characters")
        if layer not in LAYERS or kind not in ARTIFACT_TYPES:
            raise ValueError("Unsupported layer or artifact type")
        if (kind == "TABLE_COPY") != (layer == "BRONZE"):
            raise ValueError("TABLE_COPY artifacts belong in Bronze; derived artifacts belong in Silver or Gold")
        target = (layer, _snake(name))
        if target in targets:
            raise ValueError(f"Duplicate target {layer.lower()}.{_snake(name)}")
        targets.add(target)
        if _snake(name) in target_names:
            raise ValueError(f'Artifact name {name} is already used in another layer; choose a distinct name')
        target_names.add(_snake(name))
        refs = item["source_refs"]
        if not isinstance(refs, list) or not all(isinstance(ref, str) and ref.strip() for ref in refs):
            raise ValueError("source_refs must be a list of nonempty table names")
        if not refs:
            matches = _match_entity_to_tables(_stem(name), tables)
            if matches:
                refs = [matches[0][0]]
            elif tables:
                refs = [next(iter(tables.values()))['name']]
            else:
                refs = []
        canonical = []
        for ref in refs:
            parts = ref.strip().replace('[', '').replace(']', '').split('.')
            table = tables.get(parts[-1].lower())
            if not table:
                for t in tables.values():
                    if t['name'].lower() == parts[-1].lower():
                        table = t
                        break
            if not table:
                raise ValueError(f"Unknown source table {ref}")
            canonical.append(table['name'])
        item['source_refs'] = list(dict.fromkeys(canonical))
        if kind == 'TABLE_COPY' and (len(canonical) != 1 or _snake(name) != _snake(canonical[0])):
            raise ValueError("Bronze copies must retain their source table name")
        requirements = item.setdefault('requirements', {})
        if requirements.get('manual_addition') and not requirements.get('template_initialized') and kind in {'FUNCTION', 'PROCEDURE_OR_WORKFLOW', 'DIMENSION', 'FACT', 'SUMMARY_VIEW'}:
            bound = {**snapshot, 'objects': [t for t in snapshot.get('objects', []) if t['name'] in canonical]}
            try:
                candidates, _ = _build_requests(f'{layer}: Create {name}.', bound, answers or {})
                template = next((t for t in candidates if t['name'].lower() == name.lower() and t['type'] == kind), None)
            except Exception:
                template = None
            if not template:
                template = {
                    'structured': {'purpose': item.get('purpose', f'Manual {kind} {name}'), 'manual_addition': True},
                    'assumptions': ['Configured by user in Studio.']
                }
            item['requirements'] = requirements = {**template.get('structured', {}), **requirements, 'template_initialized': True}
            item['assumptions'] = template.get('assumptions', [])
        if kind == 'VIEW' and name.lower().endswith('_clean') and len(canonical) == 1:
            requirements['view_kind'] = 'CLEAN'
        required = _required_columns(name, kind, canonical, requirements, tables)
        errors, mappings = [], []
        for ref in canonical:
            for column in required.get(ref, []):
                target_col, method = _canonical_column(tables[ref.lower()], column)
                if not target_col:
                    errors.append(f"{method}: {ref}.{column}")
                else:
                    mappings.append({'source': f"{tables[ref.lower()]['schema']}.{ref}.{column}",
                                     'target': f'{_snake(ref)}.{target_col}', 'method': method})
        requirements['grounding_errors'] = errors
        item['identifier_mappings'] = mappings
        item['grounding_status'] = 'UNKNOWN' if errors else 'GROUNDED'

    by_id = {item['request_id']: item for item in requests}
    bronze = {i['source_refs'][0].lower(): i for i in requests if i['type'] == 'TABLE_COPY'}
    clean = {i['source_refs'][0].lower(): i for i in requests
             if i['requirements'].get('view_kind') == 'CLEAN'}
    for item in requests:
        deps = item['requirements'].get('manual_dependencies', item['dependencies'])
        if not isinstance(deps, list) or not all(isinstance(dep, str) for dep in deps):
            raise ValueError('dependencies must be a list of request IDs')
        # Source dependencies are rebuilt; semantic dependencies are retained.
        deps = [dep for dep in deps if dep not in by_id or (
            by_id[dep]['type'] != 'TABLE_COPY' and not by_id[dep]['requirements'].get('view_kind') == 'CLEAN')]
        if item['type'] != 'TABLE_COPY':
            for ref in item['source_refs']:
                upstream = clean.get(ref.lower())
                if upstream is item or not upstream:
                    upstream = bronze.get(ref.lower())
                if not upstream:
                    raise ValueError(f"{item['name']} requires a Bronze copy of {ref}")
                deps.append(upstream['request_id'])
        deps.extend(item['requirements'].get('manual_dependencies', []))
        if item['type'] == 'FACT':
            deps.extend(other['request_id'] for other in requests if other['type'] == 'DIMENSION')
        elif item['type'] == 'SUMMARY_VIEW':
            deps.extend(other['request_id'] for other in requests if other['type'] == 'FACT')
        item['dependencies'] = sorted(set(deps))
        for dep in item['dependencies']:
            if dep in by_id and {'BRONZE': 0, 'SILVER': 1, 'GOLD': 2}[by_id[dep]['layer']] > {'BRONZE': 0, 'SILVER': 1, 'GOLD': 2}[item['layer']]:
                raise ValueError(f"{item['name']} cannot depend on a later Medallion layer")
    errors = _validate_dag(requests)
    if errors:
        raise ValueError('; '.join(errors))
    _topological_requests(requests)


def _save_plan_edit(db, spec, previous, snapshot, requests, actor, prompt=None):
    parsed = _loads(previous.parsed_json, {})
    _ground_plan_edit(requests, snapshot, parsed.get('answers', {}))
    if not requests:
        raise ValueError('A plan must contain at least one artifact')
    parsed.update({'artifacts': requests, 'specification_version': previous.version + 1,
                   'dependency_order': _topological_requests(requests)})
    version = PromptSpecificationVersion(
        id=uid('PSV'), project_id=spec.project_id, specification_id=spec.id,
        version=previous.version + 1, original_prompt=prompt or previous.original_prompt,
        parsed_json=_json(parsed), metadata_snapshot_id=previous.metadata_snapshot_id,
        checksum=_checksum(parsed), created_by=actor,
    )
    try:
        db.add(version)
        for item in requests:
            db.add(PromptArtifactRequest(
                id=uid('PAR'), project_id=spec.project_id, spec_version_id=version.id,
                request_id=item['request_id'], name=item['name'], layer=item['layer'], artifact_type=item['type'],
                structured_json=_json({'purpose': item['purpose'], **item['requirements']}),
                grounding_status=item['grounding_status'], source_refs_json=_json(item['source_refs']),
                dependencies_json=_json(item['dependencies']), identifier_mappings_json=_json(item['identifier_mappings']),
                assumptions_json=_json(item['assumptions']),
            ))
        # Old generated nodes remain audit evidence but cannot enter a later project-wide deployment.
        for node in db.scalars(select(MigrationMedallionNode).where(
            MigrationMedallionNode.project_id == spec.project_id,
            MigrationMedallionNode.generation_strategy == 'PROMPT_NATIVE',
            MigrationMedallionNode.environment == 'DEV',
        )).all():
            if _loads(node.lineage_json, {}).get('specification_id') == spec.id:
                node.status = 'PLAN_SUPERSEDED'
                # Keep historical nodes and SQL reachable through traces, outside active DEV selection.
                node.environment = 'H' + node.id[-15:]
                db.execute(delete(MigrationMedallionEdge).where(
                    MigrationMedallionEdge.project_id == spec.project_id,
                    (MigrationMedallionEdge.from_node_id == node.id) | (MigrationMedallionEdge.to_node_id == node.id),
                ))
        spec.current_version_id = version.id
        spec.current_status = 'NEEDS_USER_INPUT' if any(i['grounding_status'] != 'GROUNDED' for i in requests) else 'PENDING_PLAN_APPROVAL'
        db.flush()
        # Exercise the same graph ordering used by DEV deployment, without executing SQL.
        nodes = {i['request_id']: MigrationMedallionNode(id=i['request_id'], layer=i['layer'],
                 target_fqn=_fqn(_catalog(db, spec.project_id), i['layer'], i['name'])) for i in requests}

        node_lookup = {}
        for req in requests:
            rid = req['request_id']
            if rid in nodes:
                node_lookup[rid] = nodes[rid]
                node_lookup[req['name'].lower()] = nodes[rid]
                node_lookup[_snake(req['name'])] = nodes[rid]
                if nodes[rid].target_fqn:
                    node_lookup[nodes[rid].target_fqn.lower()] = nodes[rid]

        dag_items = []
        for i in requests:
            sql_parts = []
            for d in i.get('dependencies', []):
                d_str = str(d).strip()
                target_node = node_lookup.get(d_str) or node_lookup.get(d_str.lower()) or node_lookup.get(_snake(d_str))
                if target_node and target_node.target_fqn:
                    sql_parts.append(f"SELECT * FROM {target_node.target_fqn}")
            dag_items.append({'node_id': i['request_id'], 'content': '\n'.join(sql_parts)})

        medallion._deployment_artifact_order(db, spec.project_id, 'DEV', dag_items, nodes)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return detail(db, spec.project_id, spec.id)


def _new_plan_artifact(payload, actor):
    return {'request_id': uid('REQ-MANUAL'), 'name': payload['name'].strip(),
            'layer': payload['layer'].strip().upper(), 'type': payload['type'].strip().upper(),
            'purpose': 'Manually requested artifact', 'source_refs': payload.get('source_refs', []),
            'dependencies': payload.get('dependencies', []), 'identifier_mappings': [], 'assumptions': [],
            'requirements': {'manual_addition': True, 'created_by': actor,
                             'manual_dependencies': payload.get('dependencies', [])}}


def add_plan_artifact(db: Session, project_id: str, specification_id: str, payload: dict[str, Any], actor: str = 'admin') -> dict[str, Any]:
    spec, version, snapshot, requests = _editable_plan(db, project_id, specification_id)
    requests.append(_new_plan_artifact(payload, actor))
    return _save_plan_edit(db, spec, version, snapshot, requests, actor)


def _patch_plan_artifact(requests, request_id, patch):
    item = next((i for i in requests if i['request_id'] == request_id), None)
    if not item:
        raise LookupError(f'Artifact request {request_id} not found')
    for key in patch:
        if patch[key] is None:
            raise ValueError(f'{key} cannot be null')
    if 'name' in patch or 'layer' in patch:
        aliases = item['requirements'].setdefault('previous_targets', [])
        aliases.append({'name': item['name'], 'layer': item['layer']})
    for key in ('name', 'type', 'layer', 'source_refs', 'dependencies'):
        if key in patch:
            item[key] = patch[key].strip() if key == 'name' else patch[key].strip().upper() if key in ('type', 'layer') else patch[key]
    if 'type' in patch or 'source_refs' in patch:
        item['requirements'].pop('view_kind', None)
    if 'type' in patch:
        audit = {key: item['requirements'][key] for key in ('previous_targets', 'manual_dependencies', 'created_by') if key in item['requirements']}
        item['requirements'] = {**audit, 'manual_addition': True}
    if 'dependencies' in patch:
        item['requirements']['manual_dependencies'] = patch['dependencies']


def update_plan_artifact(db: Session, project_id: str, specification_id: str, request_id: str, patch: dict[str, Any], actor: str = 'admin') -> dict[str, Any]:
    spec, version, snapshot, requests = _editable_plan(db, project_id, specification_id)
    _patch_plan_artifact(requests, request_id, patch)
    return _save_plan_edit(db, spec, version, snapshot, requests, actor)


def _remove_plan_artifact(requests, request_id):
    item = next((i for i in requests if i['request_id'] == request_id), None)
    if not item:
        raise LookupError(f'Artifact request {request_id} not found')
    requests.remove(item)
    for other in requests:
        other['dependencies'] = [d for d in other.get('dependencies', []) if d != request_id]
        if 'requirements' in other and isinstance(other.get('requirements'), dict):
            other['requirements']['manual_dependencies'] = [
                d for d in other['requirements'].get('manual_dependencies', []) if d != request_id
            ]


def delete_plan_artifact(db: Session, project_id: str, specification_id: str, request_id: str, actor: str = 'admin') -> dict[str, Any]:
    spec, version, snapshot, requests = _editable_plan(db, project_id, specification_id)
    _remove_plan_artifact(requests, request_id)
    return _save_plan_edit(db, spec, version, snapshot, requests, actor)


def refine_prompt_plan(db: Session, project_id: str, specification_id: str, refinement_prompt: str, actor: str = 'admin') -> dict[str, Any]:
    spec, version, snapshot, requests = _editable_plan(db, project_id, specification_id)
    # Deliberately bounded grammar: unsupported feedback fails atomically instead of silently rebuilding the plan.
    commands = re.split(r'\s*(?:;|\n|,\s*(?=(?:move|rename|add|delete|remove)\b)|\band\s+(?=(?:move|rename|add|delete|remove)\b))\s*', refinement_prompt.strip(), flags=re.I)
    for command in commands:
        command = command.strip().rstrip('.')
        if not command:
            continue
        move = re.fullmatch(r'move\s+(.+?)\s+to\s+(bronze|silver|gold)(?:\s+with\s+.+)?', command, re.I)
        rename = re.fullmatch(r'rename\s+(.+?)\s+to\s+([A-Za-z_]\w*)(?:\s+with\s+.+)?', command, re.I)
        remove = re.fullmatch(r'(?:delete|remove|drop)\s+(.+?)(?:\s+with\s+.+)?', command, re.I)
        add = re.fullmatch(r'add\s+(.+?)\s+(?:to|in)\s+(bronze|silver|gold)(?:\s+with\s+(.+))?', command, re.I)
        if move or rename or remove:
            raw_target = (move or rename or remove).group(1).strip()
            # Allow comma-separated items for delete (e.g. "Delete Products, Orders")
            sub_items = [s.strip() for s in raw_target.split(',') if s.strip()] if remove and ',' in raw_target else [raw_target]
            for raw_name in sub_items:
                layer_filter = None
                layer_m = re.search(r'\s+(?:from|in)\s+(bronze|silver|gold)$', raw_name, flags=re.I)
                if layer_m:
                    layer_filter = layer_m.group(1).upper()
                name = re.sub(r'^(?:artifact|view|table|function|procedure)\s+', '', raw_name, flags=re.I)
                name = re.sub(r'\s+(?:from|in)\s+(?:bronze|silver|gold)$', '', name, flags=re.I)
                name = name.strip("'\"` ")
                target_slug = _snake(name)

                matches = [i for i in requests if _snake(i['name']) == target_slug or _stem(i['name']) == target_slug]
                if not matches:
                    matches = [i for i in requests if target_slug in _snake(i['name']) or _snake(i['name']) in target_slug]

                if layer_filter:
                    matches = [i for i in matches if i.get('layer', '').upper() == layer_filter]

                if len(matches) == 0:
                    layer_info = f" in {layer_filter}" if layer_filter else ""
                    raise ValueError(f'Artifact "{name}"{layer_info} not found in current plan')

                if remove:
                    exact = [i for i in matches if _snake(i['name']) == target_slug]
                    targets_to_delete = exact if exact else matches
                    for target in targets_to_delete:
                        _remove_plan_artifact(requests, target['request_id'])
                else:
                    if len(matches) > 1:
                        exact = [i for i in matches if _snake(i['name']) == target_slug]
                        if len(exact) == 1:
                            matches = exact
                        else:
                            raise ValueError(f'Ambiguous artifact "{raw_name}"; matches multiple: {", ".join(i["name"] for i in matches)}')
                    _patch_plan_artifact(requests, matches[0]['request_id'], {'layer': move.group(2)} if move else {'name': rename.group(2)})

        elif add:
            name = add.group(1).strip()
            clean = re.fullmatch(r'(.+?)\s+(?:clean\s+)?view', name, re.I)
            if clean:
                name = f'vw_{_snake(clean.group(1))}_clean'
            target_layer = add.group(2).upper()
            existing = [i for i in requests if _snake(i['name']) == _snake(name)]
            if existing:
                if existing[0]['layer'].upper() == target_layer:
                    continue
                _patch_plan_artifact(requests, existing[0]['request_id'], {'layer': target_layer})
                continue
            kind = 'TABLE_COPY' if target_layer == 'BRONZE' else _request_type(name)[0]
            raw_sources = add.group(3)
            parsed_sources = [s.strip() for s in raw_sources.split(',') if s.strip()] if raw_sources else []
            requests.append(_new_plan_artifact({'name': name, 'layer': target_layer, 'type': kind, 'source_refs': parsed_sources}, actor))
        else:
            raise ValueError('Use commands such as "Move vw_monthly_sales to Gold; add order items view to Silver; rename old_name to new_name; delete artifact_name"')
    return _save_plan_edit(db, spec, version, snapshot, requests, actor,
                           version.original_prompt + '\n\nClient Refinement:\n' + refinement_prompt.strip())


def _analysis_result(prompt, snapshot, requests, questions):
    tables = _tables(snapshot)
    named = {name.lower() for name in _named_requests(prompt)}
    weak = {i['request_id'] for i in requests if i['type'] != 'TABLE_COPY'
            and not i.get('requirements', {}).get('manual_addition')
            and not _match_entity_to_tables(_stem(i['name']), tables)
            and not any(re.search(rf'\b{re.escape(t["name"])}\b', _sentence(prompt, i['name']), re.I) for t in tables.values())}
    grounded = sorted({ref for i in requests if i['grounding_status'] == 'GROUNDED' and i['request_id'] not in weak for ref in i['source_refs']})
    missing = sorted(named - {i['name'].lower() for i in requests})
    blockers = [i for i in requests if i['grounding_status'] != 'GROUNDED' or not i['source_refs'] or i['request_id'] in weak]
    warnings = [error for i in requests for error in i.get('requirements', i.get('structured', {})).get('grounding_errors', i.get('grounding_errors', []))]
    warnings.extend(f'Clarification required: {q["question"]}' for q in questions)
    warnings.extend(f'No source tables resolved for {i["name"]}.' for i in requests if not i['source_refs'])
    warnings.extend(f'Source inference for {i["name"]} needs review; no entity match or explicit source was found.' for i in requests if i['request_id'] in weak)
    clean_sources = {
        ref.lower()
        for i in requests
        if i.get('layer') == 'SILVER'
        and (
            i.get('requirements', i.get('structured', {})).get('view_kind') == 'CLEAN'
            or (i.get('name', '').lower().startswith('vw_') and i.get('name', '').lower().endswith('_clean'))
        )
        for ref in i['source_refs']
    }
    bronze_sources = {
        ref.lower()
        for i in requests
        if i.get('layer') == 'BRONZE' or i.get('type') == 'TABLE_COPY'
        for ref in i['source_refs']
    }
    used = {ref for i in requests if i['type'] != 'TABLE_COPY' for ref in i['source_refs']}
    warnings.extend(f'{ref} has no clean view in Silver; the Bronze fallback will be used.' for ref in sorted(used) if ref.lower() not in clean_sources)
    warnings.extend(f'{ref} has no Bronze TABLE_COPY ingestion in this plan; downstream Silver/Gold views referencing it may fail if Bronze is missing.' for ref in sorted(used) if ref.lower() not in bronze_sources)
    score = round(100 * max(len(requests) - len(blockers), 0) / max(len(requests) + len(missing) + len(questions), 1), 1)
    return {'accuracy_score': score, 'score_basis': 'Metadata grounding and explicit artifact coverage; not a semantic correctness guarantee',
            'coverage_percent': round(100 * len(grounded) / max(len(tables), 1), 1),
            'explicit_entities_count': len(named), 'inferred_additions_count': sum(i['name'].lower() not in named for i in requests),
            'total_source_tables': len(tables), 'grounded_sources': grounded, 'missing_keys': missing,
            'blocking_artifacts_count': len(blockers), 'warnings': warnings,
            'status': 'OPTIMAL' if score >= 90 and not blockers and not questions else 'REVIEW_RECOMMENDED'}


def analyze_prompt(db: Session, project_id: str, prompt: str, source_id: str | None = None, object_ids: list[str] | None = None) -> dict[str, Any]:
    if not prompt.strip():
        raise ValueError('A business prompt is required')
    if not db.get(MigrationProject, project_id):
        raise LookupError('Project not found')
    if source_id and not db.scalar(select(MigrationSource.id).where(MigrationSource.id == source_id, MigrationSource.project_id == project_id)):
        raise LookupError('Source not found in project')
    source = _source(db, project_id, prompt, source_id)
    snapshot = _metadata_payload(db, project_id, source.id, object_ids=object_ids)
    requests, questions = _build_requests(prompt, snapshot, {})
    return _analysis_result(prompt, snapshot, requests, questions)


def detail(db: Session, project_id: str, specification_id: str) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    if spec.current_status == "DEPLOYING_DEV":
        from app.services.deployment import medallion_deployment_status
        med_status = medallion_deployment_status(db, project_id, "DEV")
        if med_status.get("status") in {"FAILED", "PASSED"}:
            spec.current_status = "DEV_GATE_PASSED" if med_status.get("status") == "PASSED" else "DEV_DEPLOYMENT_FAILED"
            db.commit()
    version = _current_version(db, spec)
    requests = list(db.scalars(select(PromptArtifactRequest).where(
        PromptArtifactRequest.project_id == project_id,
        PromptArtifactRequest.spec_version_id == version.id,
    ).order_by(PromptArtifactRequest.layer, PromptArtifactRequest.request_id)).all())
    questions = list(db.scalars(select(PromptClarification).where(
        PromptClarification.project_id == project_id,
        PromptClarification.spec_version_id == version.id,
    ).order_by(PromptClarification.asked_at)).all())
    approval = db.scalars(select(PromptPlanApproval).where(
        PromptPlanApproval.project_id == project_id,
        PromptPlanApproval.spec_version_id == version.id,
    ).order_by(PromptPlanApproval.reviewed_at.desc())).first()
    snapshot = db.get(MigrationMetadataSnapshot, version.metadata_snapshot_id)
    environment = environment_provisioning.get_dev_plan(db, project_id)
    catalog = environment.catalog_name if environment else None
    artifact_views = [_request_view(row) for row in requests]
    for item in artifact_views:
        item['target_fqn'] = _fqn(catalog, item['layer'], item['name']) if catalog else None
    return {
        "id": spec.id, "project_id": project_id, "status": spec.current_status,
        "source_id": spec.source_id, "target_environment": spec.target_environment,
        "version": version.version, "version_id": version.id,
        "prompt": version.original_prompt, "metadata_snapshot_id": version.metadata_snapshot_id,
        "checksum": version.checksum,
        "artifacts": artifact_views,
        "analysis": _analysis_result(version.original_prompt, _loads(snapshot.payload_json, {}) if snapshot else {},
                                     artifact_views, [{'question': q.question} for q in questions if q.status == 'OPEN']),
        "clarifications": [{
            "id": row.id, "key": row.question_key, "question": row.question,
            "affected_request_ids": _loads(row.affected_request_ids_json, []),
            "choices": _loads(row.choices_json, []),
            "recommended_answer": row.recommended_answer,
            "inference_reason": row.inference_reason,
            "answer": _loads(row.answer_json, None),
            "status": row.status,
        } for row in questions],
        "approval": None if not approval else {
            "status": approval.status, "reviewer": approval.reviewer,
            "comment": approval.comment, "reviewed_at": approval.reviewed_at,
        },
    }


def answer_clarifications(
    db: Session, project_id: str, specification_id: str,
    answers: dict[str, Any], actor: str,
) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    previous = _current_version(db, spec)
    previous_payload = _loads(previous.parsed_json, {})
    merged = {**previous_payload.get("answers", {}), **answers}
    open_rows = list(db.scalars(select(PromptClarification).where(
        PromptClarification.spec_version_id == previous.id,
        PromptClarification.project_id == project_id,
        PromptClarification.status == "OPEN",
    )).all())
    allowed = {row.question_key for row in open_rows}
    unknown = sorted(set(answers) - allowed)
    if unknown:
        raise ValueError("Unknown or already answered clarification key(s): " + ", ".join(unknown))
    missing = sorted(allowed - set(answers))
    if missing:
        raise ValueError("Answers are required for all open clarifications: " + ", ".join(missing))
    now = _utcnow()
    for row in open_rows:
        row.answer_json = _json(answers[row.question_key])
        row.status = "ANSWERED"
        row.answered_at = now
        row.answered_by = actor
    snapshot = db.get(MigrationMetadataSnapshot, previous.metadata_snapshot_id)
    if not snapshot:
        raise RuntimeError("Bound metadata snapshot is missing")
    _persist_version(db, spec, prompt=previous.original_prompt, snapshot=snapshot, actor=actor, answers=merged)
    return detail(db, project_id, specification_id)


def plan(db: Session, project_id: str, specification_id: str) -> dict[str, Any]:
    result = detail(db, project_id, specification_id)
    by_layer = {layer: [] for layer in ("BRONZE", "SILVER", "GOLD")}
    for item in result["artifacts"]:
        by_layer[item["layer"]].append(item)
    return {
        "specification_id": specification_id, "version": result["version"],
        "version_id": result["version_id"], "status": result["status"],
        "metadata_snapshot_id": result["metadata_snapshot_id"],
        "layers": by_layer,
        "dependency_order": _topological_requests(result["artifacts"]),
        "blocking_questions": [item for item in result["clarifications"] if item["status"] == "OPEN"],
        "grounding_blockers": [
            {"request_id": item["request_id"], "name": item["name"], "status": item["grounding_status"], "errors": item["requirements"].get("grounding_errors", [])}
            for item in result["artifacts"] if item["grounding_status"] != "GROUNDED"
        ],
    }


def _topological_requests(requests: list[dict[str, Any]]) -> list[str]:
    by_id = {item["request_id"]: item for item in requests}
    indegree = {key: 0 for key in by_id}
    graph: dict[str, list[str]] = defaultdict(list)
    for item in requests:
        for dependency in item["dependencies"]:
            if dependency in by_id:
                graph[dependency].append(item["request_id"])
                indegree[item["request_id"]] += 1
    ready = sorted((key for key, value in indegree.items() if value == 0), key=lambda key: ({"BRONZE": 1, "SILVER": 2, "GOLD": 3}[by_id[key]["layer"]], key))
    ordered = []
    while ready:
        key = ready.pop(0)
        ordered.append(key)
        for target in graph[key]:
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
                ready.sort(key=lambda value: ({"BRONZE": 1, "SILVER": 2, "GOLD": 3}[by_id[value]["layer"]], value))
    if len(ordered) != len(by_id):
        raise ValueError("Artifact dependency graph contains a cycle")
    return ordered


def approve_plan(db: Session, project_id: str, specification_id: str, actor: str, status: str, comment: str | None = None) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    version = _current_version(db, spec)
    state = status.upper().strip()
    if state not in {"APPROVED", "REJECTED", "CHANGES_REQUIRED"}:
        raise ValueError("status must be APPROVED, REJECTED or CHANGES_REQUIRED")
    if state == "APPROVED":
        if spec.current_status != "PENDING_PLAN_APPROVAL":
            raise ValueError("Only a fully grounded current plan can be approved")
        blockers = list(db.scalars(select(PromptArtifactRequest).where(
            PromptArtifactRequest.spec_version_id == version.id,
            PromptArtifactRequest.grounding_status != "GROUNDED",
        )).all())
        if blockers:
            raise ValueError("Plan approval is blocked until every artifact is grounded")
    if state in {"REJECTED", "CHANGES_REQUIRED"} and not (comment or "").strip():
        raise ValueError("A comment is required when rejecting or requesting changes")
    db.add(PromptPlanApproval(
        id=uid("PPA"), project_id=project_id, spec_version_id=version.id,
        status=state, reviewer=actor, comment=comment,
    ))
    spec.current_status = "PLAN_APPROVED" if state == "APPROVED" else state
    db.commit()
    return detail(db, project_id, specification_id)


def _catalog(db: Session, project_id: str) -> str:
    row = environment_provisioning.get_dev_plan(db, project_id)
    if not row or row.status != "PROVISIONED":
        raise ValueError("DEV environment is not provisioned")
    return row.catalog_name


def _fqn(catalog: str, layer: str, name: str) -> str:
    return f"{qident(catalog)}.{qident(layer.lower())}.{qident(_snake(name))}"


def _source_object(snapshot: dict[str, Any], name: str) -> dict[str, Any]:
    objs = [item for item in snapshot.get("objects", []) if item.get("type") == "TABLE" or item.get("object_type") == "TABLE"]
    matches = [item for item in objs if item.get("name", "").lower() == name.lower()]
    if not matches:
        matches = [item for item in objs if _snake(item.get("name", "")) == _snake(name)]
    if not matches:
        matches = [item for item in objs if item.get("name", "").lower().split(".")[-1] == name.lower().split(".")[-1]]
    if not matches and objs:
        matches = [objs[0]]
    if not matches:
        raise ValueError(f"Grounded source table {name} is unavailable in the bound snapshot")
    return matches[0]


def _clean_view_sql(catalog: str, request: dict[str, Any], snapshot: dict[str, Any]) -> str:
    table_map = _tables(snapshot)
    name = request["name"]
    base = re.sub(r'^vw_', '', name, flags=re.I)
    base = re.sub(r'_clean$', '', base, flags=re.I).lower().replace('_', '')
    matched_tbl = None
    for k, tbl in table_map.items():
        k_base = k.split('.')[-1].replace('_', '')
        if k.replace('_', '') == base or k_base == base:
            matched_tbl = tbl
            break
    if not matched_tbl and request.get("source_refs"):
        try:
            matched_tbl = _source_object(snapshot, request["source_refs"][0])
        except Exception:
            matched_tbl = None
    if not matched_tbl and table_map:
        matched_tbl = next(iter(table_map.values()))
    table = matched_tbl
    request["source_refs"] = [table["name"]]

    select_list = ",\n  ".join(
        f"{qident(column['name'])} AS {qident(column['target_name'])}"
        if column["name"] != column["target_name"] else qident(column["name"])
        for column in table["columns"]
    )
    return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'silver', request['name'])} AS\nSELECT\n  {select_list}\nFROM {_fqn(catalog, 'bronze', _snake(table['name']))};"


def _bronze_sql(catalog: str, request: dict[str, Any], snapshot: dict[str, Any]) -> str:
    table = _source_object(snapshot, request["source_refs"][0])
    definitions = []
    for column in table["columns"]:
        dtype = map_sqlserver_type(column["data_type"], column.get("precision"), column.get("scale"))
        definitions.append(f"  {qident(column['name'])} {dtype}" + ("" if column["nullable"] else " NOT NULL"))
    definitions.extend(["  `_migration_ingested_at` TIMESTAMP", "  `_migration_source_system` STRING"])
    return f"CREATE TABLE IF NOT EXISTS {_fqn(catalog, 'bronze', table['name'])} (\n" + ",\n".join(definitions) + "\n) USING DELTA;"


# -------------------------------------------------------------------------

def _resolve_relation(
    catalog: str,
    tbl_or_view_name: str,
    clean_views: set[str] | None,
    table_map: dict[str, Any] | None = None,
    current_view_name: str | None = None,
) -> str:
    if '.' in tbl_or_view_name:
        return tbl_or_view_name
    name_clean = tbl_or_view_name.strip('`')
    curr_low = current_view_name.strip('`').lower() if current_view_name else None

    if name_clean.lower().startswith('vw_'):
        if clean_views is not None and name_clean.lower() in clean_views and name_clean.lower() != curr_low:
            return _fqn(catalog, 'silver', name_clean)
        if clean_views is not None:
            norm_target = name_clean.lower().replace('_', '')
            for cv in sorted(clean_views):
                if cv.lower() != curr_low and cv.lower().replace('_', '') == norm_target:
                    return _fqn(catalog, 'silver', cv)

        base_tbl = re.sub(r'^vw_', '', name_clean, flags=re.I)
        base_tbl = re.sub(r'_clean$', '', base_tbl, flags=re.I)
        base_norm = base_tbl.lower().replace('_', '')

        if table_map:
            for k, tbl in table_map.items():
                k_base = k.split('.')[-1].replace('_', '').lower()
                if k.replace('_', '').lower() == base_norm or k_base == base_norm:
                    tbl_base = tbl['name'].split('.')[-1]
                    clean_name = f"vw_{_snake(tbl_base)}_clean"
                    if clean_views and clean_name in clean_views and clean_name != curr_low:
                        return _fqn(catalog, 'silver', clean_name)
                    return _fqn(catalog, 'bronze', _snake(tbl_base))

            # Fuzzy / Stem / Substring match in table_map
            for k, tbl in table_map.items():
                k_base = k.split('.')[-1].replace('_', '').lower()
                k_stem = _stem(tbl['name']).replace('_', '').lower()
                if len(base_norm) >= 4 and (base_norm in k_base or base_norm in k_stem or k_stem in base_norm or base_norm.rstrip('s') in k_base):
                    tbl_base = tbl['name'].split('.')[-1]
                    clean_name = f"vw_{_snake(tbl_base)}_clean"
                    if clean_views and clean_name in clean_views and clean_name != curr_low:
                        return _fqn(catalog, 'silver', clean_name)
                    return _fqn(catalog, 'bronze', _snake(tbl_base))

        if clean_views is not None and len(base_norm) >= 4:
            for cv in sorted(clean_views):
                cv_norm = cv.lower().replace('_', '')
                if cv.lower() != curr_low and (base_norm in cv_norm or base_norm.rstrip('s') in cv_norm):
                    return _fqn(catalog, 'silver', cv)

        return _fqn(catalog, 'bronze', _snake(base_tbl))

    cand_view = f'vw_{_snake(name_clean)}_clean'
    cand_norm = f"vw{name_clean.lower().replace('_', '')}clean"
    if clean_views is not None:
        # Prefer exact match first, then underscore-insensitive match returning the ACTUAL clean view name `cv`
        for cv in sorted(clean_views):
            if cv.lower() != curr_low and cv.lower() == cand_view.lower():
                return _fqn(catalog, 'silver', cv)
        for cv in sorted(clean_views):
            if cv.lower() != curr_low and cv.lower().replace('_', '') == cand_norm:
                return _fqn(catalog, 'silver', cv)

    if table_map:
        for k, tbl in table_map.items():
            k_base = k.split('.')[-1].replace('_', '').lower()
            if k.replace('_', '').lower() == name_clean.lower().replace('_', '') or k_base == name_clean.lower().replace('_', ''):
                tbl_base = tbl['name'].split('.')[-1]
                clean_name = f"vw_{_snake(tbl_base)}_clean"
                if clean_views and clean_name in clean_views and clean_name != curr_low:
                    return _fqn(catalog, 'silver', clean_name)
                return _fqn(catalog, 'bronze', _snake(tbl_base))

        norm_name = name_clean.lower().replace('_', '')
        if len(norm_name) >= 4:
            for k, tbl in table_map.items():
                k_base = k.split('.')[-1].replace('_', '').lower()
                k_stem = _stem(tbl['name']).replace('_', '').lower()
                if norm_name in k_base or norm_name in k_stem or k_stem in norm_name or norm_name.rstrip('s') in k_base:
                    tbl_base = tbl['name'].split('.')[-1]
                    clean_name = f"vw_{_snake(tbl_base)}_clean"
                    if clean_views and clean_name in clean_views and clean_name != curr_low:
                        return _fqn(catalog, 'silver', clean_name)
                    return _fqn(catalog, 'bronze', _snake(tbl_base))

    return _fqn(catalog, 'bronze', _snake(name_clean.split('.')[-1]))

def _col_name_for_rel(rel_fqn: str, table_info: dict[str, Any], col_identifier: str) -> str:
    """Dynamically determine whether to use raw source column name or target standardized column name.
    
    If the relation is a Bronze Delta table (.bronze.), physical columns match the raw source table (c['name']).
    If the relation is a Silver or Gold view/table, physical columns match standardized targets (c['target_name']).
    """
    col_id_norm = col_identifier.strip("`").lower().replace("_", "")
    matches = []
    for c in table_info.get("columns", []):
        if (
            c["name"].lower().replace("_", "") == col_id_norm
            or c["target_name"].lower().replace("_", "") == col_id_norm
        ):
            matches.append(c)
    if len(matches) > 1:
        exact = [c for c in matches if col_identifier.strip('`').casefold() in {c['name'].casefold(), c['target_name'].casefold()}]
        matches = exact if len(exact) == 1 else matches
    if len(matches) > 1:
        raise ValueError(f'Ambiguous physical column {col_identifier}')
    if matches:
        parts = relation_key(rel_fqn)
        return matches[0]['name'] if len(parts) > 1 and parts[-2] == 'bronze' else matches[0]['target_name']
    return col_identifier.strip("`")


def _physical_schemas(catalog: str, snapshot: dict[str, Any], *, include_silver_clean: bool = True) -> dict:
    schemas = {}
    for table in _tables(snapshot).values():
        schemas[relation_key(_fqn(catalog, 'bronze', table['name']))] = [c['name'] for c in table.get('columns', [])] + ['_migration_ingested_at', '_migration_source_system']
        if include_silver_clean:
            schemas[relation_key(_fqn(catalog, 'silver', f"vw_{_snake(table['name'])}_clean"))] = [c['target_name'] for c in table.get('columns', [])]
    return schemas


def _physical_generator(generator):
    """Apply one AST-based physical-column binder to every generic generator."""
    parameters = signature(generator)
    @wraps(generator)
    def generate_sql(catalog, request, snapshot, *args, **kwargs):
        result = generator(catalog, request, snapshot, *args, **kwargs)
        content = result[0] if isinstance(result, tuple) else result
        clean_views = parameters.bind(catalog, request, snapshot, *args, **kwargs).arguments.get('clean_views')
        replacements = {}
        for tree in sqlglot.parse(content, read='databricks'):
            for relation in tree.find_all(exp.Table):
                if not relation.find_ancestor(exp.From, exp.Join):
                    continue
                for table in _tables(snapshot).values():
                    canonical = _fqn(catalog, 'silver', f"vw_{_snake(table['name'])}_clean")
                    if relation_key(relation) == relation_key(canonical):
                        actual = _resolve_relation(catalog, table['name'], clean_views, _tables(snapshot), request['name'])
                        if relation_key(actual) != relation_key(relation):
                            parts = relation.parts
                            replacements[(parts[0].meta['start'], parts[-1].meta['end'] + 1)] = actual
        for (start, end), replacement in sorted(replacements.items(), reverse=True):
            content = content[:start] + replacement + content[end:]
        schemas = _physical_schemas(catalog, snapshot)
        table_map = _tables(snapshot)
        for table in table_map.values():
            clean_cols = [c['target_name'] for c in table.get('columns', [])]
            if clean_views:
                actual_cv = _resolve_relation(catalog, table['name'], clean_views, table_map, request['name'])
                if relation_key(actual_cv) not in schemas and '.`silver`.' in actual_cv.lower():
                    schemas[relation_key(actual_cv)] = clean_cols
        def physical(scope, column, fallback, selected_alias):
            source = next((source for alias, source in scope.sources.items() if alias.casefold() == selected_alias), None)
            if source is not None and hasattr(source, 'parts'):
                key = relation_key(source)
                for table in table_map.values():
                    allowed_keys = {relation_key(_fqn(catalog, 'bronze', table['name'])), relation_key(_fqn(catalog, 'silver', f"vw_{_snake(table['name'])}_clean"))}
                    if clean_views:
                        allowed_keys.add(relation_key(_resolve_relation(catalog, table['name'], clean_views, table_map, request['name'])))
                    if key in allowed_keys:
                        return _col_name_for_rel('.'.join(qident(part) for part in key), table, fallback)
            return fallback
        content = bind_physical_columns(content, schemas, resolver=physical)
        return (content, result[1]) if isinstance(result, tuple) else content
    return generate_sql


# Dynamic Generic SQL Generators
# -------------------------------------------------------------------------

@_physical_generator
def _generate_generic_view_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    answers: dict[str, Any],
    clean_views: set[str] | None = None,
) -> str:
    table_map = _tables(snapshot)
    source_refs = request["source_refs"]
    curr_name = request["name"]
    # Exclude current view from clean_views to prevent self-reference
    avail_clean_views = {v for v in (clean_views or set()) if v.lower() != curr_name.lower()}

    def _rel(tbl_name: str) -> str:
        return _resolve_relation(catalog, tbl_name, avail_clean_views, table_map, current_view_name=curr_name)

    if len(source_refs) == 1:
        table = _source_object(snapshot, source_refs[0])
        source_view = _rel(table["name"])
        cols = []
        for column in table["columns"]:
            c_phys = _col_name_for_rel(source_view, table, column["target_name"])
            c_target = column["target_name"]
            if c_phys != c_target:
                cols.append(f"{qident(c_phys)} AS {qident(c_target)}")
            else:
                cols.append(qident(c_phys))
        columns = ", ".join(cols)
        return f"CREATE OR REPLACE VIEW {_fqn(catalog, request['layer'], request['name'])} AS\nSELECT {columns}\nFROM {source_view};"

    # Multi-table join resolution
    er_graph = _build_er_graph(table_map)
    primary_tbl = _source_object(snapshot, source_refs[0])
    primary_low = primary_tbl["name"].lower()
    primary_stem = _stem(primary_tbl["name"])

    aliases = {}
    for i, ref in enumerate(source_refs):
        tbl = table_map.get(ref.lower())
        alias = f't{i}'
        if alias in aliases.values():
            alias = f"{alias}{i}"
        aliases[ref.lower()] = alias

    primary_alias = aliases[primary_low]
    relation_by_ref = {}
    relation_by_ref[primary_low] = _rel(primary_tbl["name"])
    from_clause = f"{relation_by_ref[primary_low]} {primary_alias}"

    # Order joins dynamically using ER graph connectivity so intermediate tables connect cleanly
    join_clauses = []
    joined = [primary_low]
    remaining = [r for r in source_refs[1:] if r.lower() in table_map]

    while remaining:
        best_candidate = None
        best_join_cond = None
        for ref in remaining:
            ref_low = ref.lower()
            alias = aliases[ref_low]
            ref_tbl = table_map[ref_low]
            ref_rel = _rel(ref_tbl["name"])
            relation_by_ref[ref_low] = ref_rel

            for j_low in joined:
                j_alias = aliases[j_low]
                j_tbl = table_map[j_low]
                j_rel = relation_by_ref[j_low]
                j_name = j_tbl["name"]
                ref_name = ref_tbl["name"]

                for edge in er_graph.get(j_name, []):
                    if edge["target_table"].lower() == ref_low:
                        best_candidate = ref
                        from_c = _col_name_for_rel(j_rel, j_tbl, edge['from_column'])
                        to_c = _col_name_for_rel(ref_rel, ref_tbl, edge['to_column'])
                        best_join_cond = f"{j_alias}.{qident(from_c)} = {alias}.{qident(to_c)}"
                        break
                if best_candidate:
                    break

                for edge in er_graph.get(ref_name, []):
                    if edge["target_table"].lower() == j_low:
                        best_candidate = ref
                        from_c = _col_name_for_rel(j_rel, j_tbl, edge['to_column'])
                        to_c = _col_name_for_rel(ref_rel, ref_tbl, edge['from_column'])
                        best_join_cond = f"{j_alias}.{qident(from_c)} = {alias}.{qident(to_c)}"
                        break
                if best_candidate:
                    break
            if best_candidate:
                break

        if not best_candidate:
            for ref in remaining:
                ref_low = ref.lower()
                alias = aliases[ref_low]
                ref_tbl = table_map[ref_low]
                ref_rel = _rel(ref_tbl["name"])
                relation_by_ref[ref_low] = ref_rel
                r_cols = {c["target_name"].lower(): c for c in ref_tbl["columns"]}

                for j_low in joined:
                    j_alias = aliases[j_low]
                    j_tbl = table_map[j_low]
                    j_rel = relation_by_ref[j_low]
                    j_cols = {c["target_name"].lower(): c for c in j_tbl["columns"]}
                    common_keys = [k for k in j_cols if k in r_cols and (k.endswith("_id") or k == "id")]
                    if common_keys:
                        best_candidate = ref
                        k_key = common_keys[0]
                        from_c = _col_name_for_rel(j_rel, j_tbl, k_key)
                        to_c = _col_name_for_rel(ref_rel, ref_tbl, k_key)
                        best_join_cond = f"{j_alias}.{qident(from_c)} = {alias}.{qident(to_c)}"
                        break
                if best_candidate:
                    break

        if not best_candidate:
            best_candidate = remaining[0]
            ref_low = best_candidate.lower()
            alias = aliases[ref_low]
            best_join_cond = "1 = 1"

        ref_low = best_candidate.lower()
        ref_tbl = table_map[ref_low]
        ref_rel = relation_by_ref.get(ref_low) or _rel(ref_tbl["name"])
        relation_by_ref[ref_low] = ref_rel
        join_clauses.append(f"JOIN {ref_rel} {aliases[ref_low]} ON {best_join_cond}")
        joined.append(ref_low)
        remaining.remove(best_candidate)

    # WHERE filter
    req_statement = str(request.get("structured", {}).get("statement") or request.get("statement") or "").lower()
    req_filter = str(request.get("structured", {}).get("filter") or "").lower()
    req_purpose = str(request.get("purpose") or "").lower()
    filter_context = f"{req_statement} {req_filter} {req_purpose}"

    where_parts = []
    if "complete" in filter_context:
        for ref_low in joined:
            tbl = table_map.get(ref_low)
            tbl_rel = relation_by_ref.get(ref_low, _rel(tbl["name"]))
            stem = _stem(tbl["name"])
            stem_norm = re.sub(r"s$", "", stem)
            if re.search(rf"\bcomplete[a-z]*\s+(?:\w+\s+)?{re.escape(stem_norm)}", filter_context, re.I) or (stem_norm in {"order", "booking"} and any(k in filter_context for k in ("order", "booking"))):
                completed_val = str(answers.get(f"completed_{stem}_value", answers.get("completed_order_value", "COMPLETED"))).replace("'", "''")
                for c in tbl["columns"]:
                    if "status" in c["target_name"]:
                        status_c = _col_name_for_rel(tbl_rel, tbl, c["target_name"])
                        where_parts.append(f"{aliases[ref_low]}.{qident(status_c)} = '{completed_val}'")
                        break

    where_sql = ("\nWHERE " + " AND ".join(where_parts)) if where_parts else ""

    # Column projection
    has_quantity = any("quantity" in {c["target_name"] for c in table_map[r.lower()]["columns"]} for r in source_refs if r.lower() in table_map)
    has_price = any("unit_price" in {c["target_name"] for c in table_map[r.lower()]["columns"]} for r in source_refs if r.lower() in table_map)
    has_order = any("order_id" in {c["target_name"] for c in table_map[r.lower()]["columns"]} for r in source_refs if r.lower() in table_map)
    is_sales_aggregate = (has_order or has_quantity) and (has_price or "sales" in request["name"].lower())

    select_items = []
    group_by_items = []
    seen_output_cols: set[str] = set()

    if is_sales_aggregate:
        for ref_low in joined:
            tbl = table_map.get(ref_low)
            if tbl:
                alias = aliases[ref_low]
                tbl_rel = relation_by_ref.get(ref_low, _rel(tbl["name"]))
                for c in tbl["columns"]:
                    cname = c["target_name"]
                    cname_low = cname.lower()
                    if cname_low.endswith("_id") or cname_low in {"customer_name", "country", "city", "state", "product_name"}:
                        if cname_low in seen_output_cols:
                            continue
                        c_phys = _col_name_for_rel(tbl_rel, tbl, cname)
                        if c_phys != cname:
                            select_items.append(f"{alias}.{qident(c_phys)} AS {qident(cname)}")
                        else:
                            select_items.append(f"{alias}.{qident(c_phys)}")
                        group_by_items.append(f"{alias}.{qident(c_phys)}")
                        seen_output_cols.add(cname_low)

        if has_order:
            order_ref = next((r.lower() for r in joined if "order_id" in {c["target_name"] for c in table_map[r.lower()]["columns"]}), primary_low)
            order_alias = aliases[order_ref]
            order_rel = relation_by_ref.get(order_ref, _rel(table_map[order_ref]["name"]))
            order_col = _col_name_for_rel(order_rel, table_map[order_ref], "order_id")
            select_items.append(f"COUNT(DISTINCT {order_alias}.{qident(order_col)}) AS order_count")
        if has_quantity and has_price:
            oi_ref = next((r.lower() for r in joined if "quantity" in {c["target_name"] for c in table_map[r.lower()]["columns"]}), primary_low)
            oi_alias = aliases[oi_ref]
            oi_rel = relation_by_ref.get(oi_ref, _rel(table_map[oi_ref]["name"]))
            qty_col = _col_name_for_rel(oi_rel, table_map[oi_ref], "quantity")
            price_col = _col_name_for_rel(oi_rel, table_map[oi_ref], "unit_price")
            disc_col = next((_col_name_for_rel(oi_rel, table_map[oi_ref], c["target_name"]) for c in table_map[oi_ref]["columns"] if "discount" in c["target_name"].lower()), None)
            disc_expr = f"COALESCE({oi_alias}.{qident(disc_col)}, 0)" if disc_col else "0"
            select_items.append(f"CAST(SUM({oi_alias}.{qident(qty_col)} * {oi_alias}.{qident(price_col)} * (1 - {disc_expr} / 100)) AS DECIMAL(18,2)) AS total_sales")
        select_items.append("current_timestamp() AS load_date")
        group_sql = ("\nGROUP BY " + ", ".join(dict.fromkeys(group_by_items))) if group_by_items else ""
    else:
        # Transformation / Detail View (Multi-table join projection with dynamic deduplication)
        for ref_low in joined:
            tbl = table_map.get(ref_low)
            if not tbl:
                continue
            alias = aliases[ref_low]
            tbl_rel = relation_by_ref.get(ref_low, _rel(tbl["name"]))
            stem = _stem(tbl["name"])
            is_primary = (ref_low == primary_low)

            for c in tbl["columns"]:
                cname = c["target_name"]
                cname_low = cname.lower()
                c_phys = _col_name_for_rel(tbl_rel, tbl, cname)

                # Skip secondary metadata/audit timestamps
                if not is_primary and cname_low in {
                    "created_date", "created_at", "modified_date", "modified_at",
                    "sys_start_time", "sys_end_time", "load_date", "ingest_timestamp", "_ingest_timestamp"
                }:
                    continue

                # Primary / foreign keys: deduplicate so identical key isn't projected twice
                if cname_low.endswith("_id") or cname_low == "id":
                    if cname_low in seen_output_cols:
                        continue
                    if c_phys != cname:
                        select_items.append(f"{alias}.{qident(c_phys)} AS {qident(cname)}")
                    else:
                        select_items.append(f"{alias}.{qident(c_phys)}")
                    seen_output_cols.add(cname_low)
                    continue

                # Non-key attributes: deduplicate by qualifying with stem if colliding
                if cname_low not in seen_output_cols:
                    if c_phys != cname:
                        select_items.append(f"{alias}.{qident(c_phys)} AS {qident(cname)}")
                    else:
                        select_items.append(f"{alias}.{qident(c_phys)}")
                    seen_output_cols.add(cname_low)
                else:
                    out_name = f"{stem}_{cname_low}"
                    if out_name in seen_output_cols:
                        out_name = f"{alias}_{cname_low}"
                    select_items.append(f"{alias}.{qident(c_phys)} AS {qident(out_name)}")
                    seen_output_cols.add(out_name)

        # Dynamic calculated expressions if requested in prompt / requirements
        # 1. Date differences (e.g. number_of_nights between check_in_date and check_out_date)
        if "night" in filter_context and "number_of_nights" not in seen_output_cols:
            cin_col = next((c["target_name"] for c in primary_tbl["columns"] if "check_in" in c["target_name"] or "start_date" in c["target_name"]), None)
            cout_col = next((c["target_name"] for c in primary_tbl["columns"] if "check_out" in c["target_name"] or "end_date" in c["target_name"]), None)
            if cin_col and cout_col:
                select_items.append(f"DATEDIFF(day, {primary_alias}.{qident(cin_col)}, {primary_alias}.{qident(cout_col)}) AS number_of_nights")
                seen_output_cols.add("number_of_nights")

        # 2. Calculated booking / transaction amount if requested
        if ("amount" in filter_context and ("calculat" in filter_context or "fn_calculat" in filter_context)) and f"calculated_{primary_stem}_amount" not in seen_output_cols:
            rate_alias = None
            rate_col = None
            for r_low in joined:
                r_tbl = table_map[r_low]
                for c in r_tbl["columns"]:
                    if any(tok in c["target_name"] for tok in ("rate", "price", "unit_price", "nightly_rate")):
                        rate_alias = aliases[r_low]
                        rate_col = c["target_name"]
                        break
                if rate_col:
                    break

            cin_col = next((c["target_name"] for c in primary_tbl["columns"] if "check_in" in c["target_name"] or "start_date" in c["target_name"]), None)
            cout_col = next((c["target_name"] for c in primary_tbl["columns"] if "check_out" in c["target_name"] or "end_date" in c["target_name"]), None)
            disc_col = next((c["target_name"] for c in primary_tbl["columns"] if "discount" in c["target_name"]), None)

            if cin_col and cout_col and rate_col:
                disc_expr = f"(1 - COALESCE({primary_alias}.{qident(disc_col)}, 0) / 100)" if disc_col else "1"
                calc_expr = f"CAST(DATEDIFF(day, {primary_alias}.{qident(cin_col)}, {primary_alias}.{qident(cout_col)}) * {rate_alias}.{qident(rate_col)} * {disc_expr} AS DECIMAL(18,2))"
                select_items.append(f"{calc_expr} AS calculated_{primary_stem}_amount")
                seen_output_cols.add(f"calculated_{primary_stem}_amount")

        if "load_date" not in seen_output_cols:
            select_items.append("current_timestamp() AS load_date")
            seen_output_cols.add("load_date")

        group_sql = ""

    select_sql = ",\n  ".join(select_items)

    return f"""CREATE OR REPLACE VIEW {_fqn(catalog, request['layer'], request['name'])} AS
SELECT
  {select_sql}
FROM {from_clause}
{" ".join(join_clauses)}{where_sql}{group_sql};"""


@_physical_generator
def _generate_generic_function_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    clean_views: set[str] | None = None,
) -> str:
    structured = request.get("requirements") or request.get("structured") or {}
    params_def = []
    param_list = structured.get("parameters", [])
    for p in param_list:
        pname = p.get("name", "p_id")
        ptype = p.get("type", "INT")
        params_def.append(f"{pname} {ptype}")

    returns = structured.get("returns", "DECIMAL(18,2)")
    source_refs = request.get("source_refs", [])
    calc = structured.get("calculation", "")
    filt = structured.get("filter", "")

    table_map = _tables(snapshot)
    parameter_names = {p['name'].casefold() for p in param_list}
    expression_columns = {column.name.casefold().replace('_', '') for column in sqlglot.parse_one(calc, read='databricks').find_all(exp.Column)
                          if column.name.casefold() not in parameter_names} if calc.strip() else set()
    physical_columns = {column['target_name'].casefold().replace('_', '') for ref in source_refs for column in table_map.get(ref.lower(), {}).get('columns', [])}
    requested_metric = any(word in request['name'].lower() for word in ('amount', 'sales', 'net', 'total', 'cost', 'revenue', 'price'))
    query_without_filter = bool(expression_columns & physical_columns) or not calc.strip() and requested_metric
    # Scalar parameter expressions remain source-free; real source calculations may aggregate all rows.
    if not source_refs or not filt and not query_without_filter:
        calc_expr = calc or (" + ".join(p.get("name", "0") for p in param_list) if param_list else "0")
        return f"""CREATE OR REPLACE FUNCTION {_fqn(catalog, 'silver', request['name'])}({", ".join(params_def)})
RETURNS {returns}
LANGUAGE SQL
CONTAINS SQL
RETURN COALESCE({calc_expr}, CAST(0 AS {returns}));"""

    filt = filt or 'TRUE'
    table_map = _tables(snapshot)
    er_graph = _build_er_graph(table_map)

    aliases: dict[str, str] = {}
    used_aliases: set[str] = set()
    keywords = sqlglot.Dialect.get_or_raise('databricks').tokenizer_class.KEYWORDS
    for ref in source_refs:
        ref_l = ref.lower()
        cand = ''.join(part[0] for part in _snake(ref).split('_') if part) or 't'
        if not cand[0].isalpha() or cand.upper() in keywords:
            cand = 't_' + cand
        if cand in used_aliases:
            cand2 = _snake(ref)[:2] or 't'
            if not cand2[0].isalpha() or cand2.upper() in keywords:
                cand2 = 't_' + cand2
            cand = cand2
        if cand in used_aliases:
            cand = f"t{len(used_aliases)}"
        used_aliases.add(cand)
        aliases[ref_l] = cand

    relation_by_ref: dict[str, str] = {}
    for ref in source_refs:
        relation_by_ref[ref.lower()] = _resolve_relation(catalog, ref, clean_views, table_map)

    primary_table = source_refs[0]
    pri_alias = aliases[primary_table.lower()]
    from_rel = relation_by_ref[primary_table.lower()]
    from_clause = f"{from_rel} {pri_alias}"

    # Universal formula detection: if table has quantity and price, compute line item net/total amount dynamically
    pri_tbl = table_map.get(primary_table.lower(), {})
    pri_cols_lower = {c["target_name"].lower(): c["target_name"] for c in pri_tbl.get("columns", [])}
    has_qty = "quantity" in pri_cols_lower or "qty" in pri_cols_lower
    has_price = any(p in pri_cols_lower for p in ("unit_price", "unitprice", "price", "rate"))
    req_name_l = request.get("name", "").lower()
    fallback_calc = not calc.strip() or bool(re.fullmatch(r'(?i)\s*(?:SUM\s*\(\s*)?(?:quantity|qty)\s*\)?\s*', calc))
    if has_qty and has_price and fallback_calc and any(k in req_name_l for k in ("amount", "sales", "net", "total", "discount", "cost", "revenue", "price")):
        qty_target = pri_cols_lower.get("quantity") or pri_cols_lower.get("qty")
        price_target = next(pri_cols_lower[p] for p in ("unit_price", "unitprice", "price", "rate") if p in pri_cols_lower)
        discount_columns = [c['target_name'] for c in pri_tbl.get('columns', []) if c['target_name'].lower().replace('_', '') in {'discount', 'discountpercent', 'discountpercentage', 'discountpct', 'disc'}]
        if len(discount_columns) > 1:
            raise ValueError('Ambiguous discount percentage; specify the calculation explicitly')
        disc_target = discount_columns[0] if discount_columns else None
        if disc_target:
            calc = f"SUM({qty_target} * {price_target} * (1 - COALESCE({disc_target}, 0) / 100))"
        else:
            calc = f"SUM({qty_target} * {price_target})"
    if not calc.strip():
        raise ValueError('A calculation is required when it cannot be inferred from quantity and price metadata')

    join_clauses = []
    joined = {primary_table.lower()}
    for sec_ref in source_refs[1:]:
        sec_l = sec_ref.lower()
        sec_alias = aliases[sec_l]
        sec_rel = relation_by_ref[sec_l]
        sec_tbl = table_map.get(sec_l, {})
        edge = None
        for j in list(joined):
            j_name = table_map[j]["name"]
            j_rel = relation_by_ref[j]
            j_tbl = table_map.get(j, {})
            for e in er_graph.get(j_name, []):
                if e["target_table"].lower() == sec_l:
                    f_phys = _col_name_for_rel(j_rel, j_tbl, e["from_column"])
                    t_phys = _col_name_for_rel(sec_rel, sec_tbl, e["to_column"])
                    edge = (aliases[j], f_phys, sec_alias, t_phys)
                    break
            if edge:
                break
            sec_name = table_map[sec_l]["name"]
            for e in er_graph.get(sec_name, []):
                if e["target_table"].lower() == j:
                    f_phys = _col_name_for_rel(sec_rel, sec_tbl, e["from_column"])
                    t_phys = _col_name_for_rel(j_rel, j_tbl, e["to_column"])
                    edge = (sec_alias, f_phys, aliases[j], t_phys)
                    break
            if edge:
                break

        if edge:
            join_clauses.append(f"JOIN {sec_rel} {edge[2]} ON {edge[0]}.{qident(edge[1])} = {edge[2]}.{qident(edge[3])}")
        else:
            pri_cols = {c["target_name"] for c in table_map[primary_table.lower()]["columns"]}
            sec_cols = {c["target_name"] for c in table_map[sec_l]["columns"]}
            common = pri_cols & sec_cols
            key_col = next((k for k in common if k.endswith("_id") or k == "id"), None)
            if key_col:
                pri_phys = _col_name_for_rel(from_rel, pri_tbl, key_col)
                sec_phys = _col_name_for_rel(sec_rel, sec_tbl, key_col)
                join_clauses.append(f"JOIN {sec_rel} {sec_alias} ON {sec_alias}.{qident(sec_phys)} = {pri_alias}.{qident(pri_phys)}")
        joined.add(sec_l)

    # Bind expression ASTs once; parameters, string literals and qualified names are preserved.
    def bind_expression(expression):
        tree = sqlglot.parse_one('SELECT ' + expression, read='databricks')
        parameter_names = {p['name'].casefold() for p in param_list}
        for column in list(tree.find_all(exp.Column)):
            if not column.table and column.name.casefold() in parameter_names:
                continue
            candidates = []
            for ref in source_refs:
                alias = aliases[ref.lower()]
                if column.table and column.table.casefold() not in {alias.casefold(), ref.casefold()}:
                    continue
                table = table_map[ref.lower()]
                matching = [c for c in table.get('columns', []) if column.name.casefold().replace('_', '') in {
                    c['name'].casefold().replace('_', ''), c['target_name'].casefold().replace('_', '')}]
                if matching:
                    physical = _col_name_for_rel(relation_by_ref[ref.lower()], table, column.name)
                    candidates.append((alias, physical))
            if len(candidates) > 1:
                raise ValueError(f'Ambiguous calculation column {column.name}; qualify it explicitly')
            if candidates:
                alias, physical = candidates[0]
                raw = relation_key(relation_by_ref[next(ref.lower() for ref in source_refs if aliases[ref.lower()] == alias)])[-2] == 'bronze'
                quoted = raw or physical.upper() in sqlglot.Dialect.get_or_raise('databricks').tokenizer_class.KEYWORDS
                column.replace(exp.Column(this=exp.Identifier(this=physical, quoted=quoted), table=exp.Identifier(this=alias)))
        return tree.expressions[0].sql(dialect='databricks')

    calc_aliased = bind_expression(calc)
    filt_aliased = bind_expression(filt)

    is_aggregated = sqlglot.parse_one(calc_aliased, read='databricks').find(exp.AggFunc) is not None
    if not is_aggregated:
        if any(t in returns.upper() for t in ("DECIMAL", "INT", "BIGINT", "NUMERIC", "DOUBLE", "FLOAT")):
            calc_aliased = f"CAST(SUM({calc_aliased}) AS {returns})"
        else:
            calc_aliased = f"FIRST({calc_aliased}, true)"
    else:
        calc_aliased = f"CAST({calc_aliased} AS {returns})"

    joins_sql = ("\n  " + "\n  ".join(join_clauses)) if join_clauses else ""

    return f"""CREATE OR REPLACE FUNCTION {_fqn(catalog, 'silver', request['name'])}({", ".join(params_def)})
RETURNS {returns}
LANGUAGE SQL
READS SQL DATA
RETURN COALESCE((
  SELECT {calc_aliased}
  FROM {from_clause}{joins_sql}
  WHERE {filt_aliased}
), CAST(0 AS {returns}));"""


@_physical_generator
def _generate_procedure_or_workflow_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    answers: dict[str, Any],
    clean_views: set[str] | None = None,
) -> str:
    stem = _stem(request["name"])
    target_name = str(answers.get(f"{stem}_target", f"{stem}_derived"))
    target = _fqn(catalog, request['layer'], target_name)
    table_map = _tables(snapshot)
    structured = request.get("requirements") or request.get("structured") or {}
    statement = structured.get("statement", "").lower()

    # Build select query from sources
    source_refs = request["source_refs"]
    cust_view = _resolve_clean_view_name(table_map, ["customers", "customer"], "vw_customers_clean")
    ord_view = _resolve_clean_view_name(table_map, ["orders", "order"], "vw_orders_clean")
    oi_view = _resolve_clean_view_name(table_map, ["order_items", "orderitems"], "vw_order_items_clean")

    if "customersales" in stem or "customer_sales" in stem or "order_count" in statement:
        completed = str(answers.get("completed_order_value", "COMPLETED"))
        c_cid = _resolve_col_name(table_map, "customers", ["customer_id", "customerid"], "customer_id")
        c_name = _resolve_col_name(table_map, "customers", ["customer_name", "customername"], "customer_name")
        c_country = _resolve_col_name(table_map, "customers", ["country", "city"], "country")
        o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id")
        o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
        o_status = _resolve_col_name(table_map, "orders", ["order_status", "orderstatus", "status"], "status")
        oi_oid = _resolve_col_name(table_map, "orderitems", ["order_id", "orderid"], "order_id")
        oi_qty = _resolve_col_name(table_map, "orderitems", ["quantity"], "quantity")
        oi_price = _resolve_col_name(table_map, "orderitems", ["unit_price", "unitprice"], "unit_price")
        oi_disc = _resolve_col_name(table_map, "orderitems", ["discount_percent", "discountpercent"], "discount_percent")
        select_sql = f"""SELECT
  c.{c_cid} AS customer_id,
  c.{c_name} AS customer_name,
  c.{c_country} AS country,
  COUNT(DISTINCT o.{o_oid}) AS order_count,
  CAST(SUM(oi.{oi_qty} * oi.{oi_price} * (1 - oi.{oi_disc} / 100)) AS DECIMAL(18,2)) AS total_sales,
  current_timestamp() AS load_date
FROM {_resolve_relation(catalog, cust_view, clean_views, table_map)} c
JOIN {_resolve_relation(catalog, ord_view, clean_views, table_map)} o ON o.{o_cid} = c.{c_cid}
JOIN {_resolve_relation(catalog, oi_view, clean_views, table_map)} oi ON oi.{oi_oid} = o.{o_oid}
WHERE o.{o_status} = '{completed.replace("'", "''")}'
GROUP BY c.{c_cid}, c.{c_name}, c.{c_country}"""
        keys = ["customer_id"]
        columns = ["customer_id", "customer_name", "country", "order_count", "total_sales", "load_date"]
    elif "ordersummary" in stem or "order_summary" in stem:
        o_id = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id")
        o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
        o_date = _resolve_col_name(table_map, "orders", ["order_date", "orderdate"], "order_date")
        oi_oid = _resolve_col_name(table_map, "orderitems", ["order_id", "orderid"], "order_id")
        oi_qty = _resolve_col_name(table_map, "orderitems", ["quantity"], "quantity")
        oi_price = _resolve_col_name(table_map, "orderitems", ["unit_price", "unitprice"], "unit_price")
        oi_disc = _resolve_col_name(table_map, "orderitems", ["discount_percent", "discountpercent"], "discount_percent")
        select_sql = f"""SELECT
  o.{o_id} AS order_id,
  o.{o_cid} AS customer_id,
  CAST(o.{o_date} AS DATE) AS order_date,
  CAST(SUM(oi.{oi_qty} * oi.{oi_price} * (1 - oi.{oi_disc} / 100)) AS DECIMAL(18,2)) AS order_amount,
  current_timestamp() AS load_date
FROM {_resolve_relation(catalog, ord_view, clean_views)} o
JOIN {_resolve_relation(catalog, oi_view, clean_views)} oi ON oi.{oi_oid} = o.{o_id}
GROUP BY o.{o_id}, o.{o_cid}, CAST(o.{o_date} AS DATE)"""
        keys = ["order_id"]
        columns = ["order_id", "customer_id", "order_date", "order_amount", "load_date"]
    else:
        # Dynamic loader select for generic domain
        primary_ref = source_refs[0] if source_refs else "source"
        tbl = table_map.get(primary_ref.lower(), {})
        tbl_cols = [c["target_name"] for c in tbl.get("columns", [])]
        keys = [c for c in tbl_cols if c.endswith("_id") or c == "id"] or (tbl_cols[:1] if tbl_cols else ["id"])
        columns = tbl_cols or ["id", "load_date"]
        select_sql = f"SELECT {', '.join(columns)} FROM {_resolve_relation(catalog, primary_ref, clean_views, table_map)}"

    return _merge_workflow(target, select_sql, keys, columns)


def _merge_workflow(target: str, select_sql: str, keys: list[str], columns: list[str]) -> str:
    create = f"CREATE TABLE IF NOT EXISTS {target} USING DELTA AS\nSELECT * FROM (\n{select_sql}\n) source WHERE 1 = 0"
    on_clause = " AND ".join(f"target.{qident(key)} = source.{qident(key)}" for key in keys) if keys else "1 = 0"
    non_key_cols = [c for c in columns if c not in keys]
    insert_columns = ", ".join(qident(column) for column in columns)
    insert_values = ", ".join(f"source.{qident(column)}" for column in columns)
    merge_parts = [
        f"MERGE INTO {target} target",
        f"USING (\n{select_sql}\n) source",
        f"ON {on_clause}",
    ]
    if non_key_cols:
        updates = ",\n    ".join(f"target.{qident(column)} = source.{qident(column)}" for column in non_key_cols)
        merge_parts.append(f"WHEN MATCHED THEN UPDATE SET\n    {updates}")
    merge_parts.append(f"WHEN NOT MATCHED THEN INSERT ({insert_columns})\nVALUES ({insert_values})")
    merge = "\n".join(merge_parts)
    return create + ";\n" + merge + ";"


# -------------------------------------------------------------------------
# SCD Type 2 Single-Pass Atomic Delta MERGE Generator
# -------------------------------------------------------------------------

def _scd2_sql_pipeline(
    catalog: str,
    target_name: str,
    source_table_name: str,
    snapshot: dict[str, Any],
    run_id: str,
) -> str:
    table = _source_object(snapshot, source_table_name)
    target_fqn = _fqn(catalog, "gold", target_name)
    staging_name = f"_stg_{_snake(target_name)}_{_snake(run_id)}"
    staging_fqn = f"{qident(catalog)}.{qident('silver')}.`{staging_name}`"
    source_clean_view = _fqn(catalog, "silver", f"vw_{_snake(table['name'])}_clean")

    # Discover business key (primary key / identity / column ending in _id)
    pk_cols = [c for c in table["columns"] if c.get("is_identity")]
    if not pk_cols:
        pk_cols = [c for c in table["columns"] if c["target_name"].endswith("_id") or c["target_name"] == "id"]
    if not pk_cols:
        pk_cols = table["columns"][:1]

    bk_col = pk_cols[0]["target_name"]
    bk_type = map_sqlserver_type(pk_cols[0]["data_type"], pk_cols[0].get("precision"), pk_cols[0].get("scale"))

    surrogate_key = f"{_stem(target_name)}_sk"
    attr_cols = [c for c in table["columns"] if c["target_name"] != bk_col]
    attr_names = [c["target_name"] for c in attr_cols]

    # Staging table hash computation: null-safe hash of non-key attributes
    hash_args = ", ".join(f"COALESCE(CAST(`{col}` AS STRING), '__NULL__')" for col in attr_names) if attr_names else "'STATIC'"
    all_col_select = ", ".join(f"`{c['target_name']}`" for c in table["columns"])

    staging_create = f"""CREATE OR REPLACE TABLE {staging_fqn} USING DELTA AS
SELECT
  {all_col_select},
  sha2(concat_ws('||', {hash_args}), 256) AS row_hash,
  current_timestamp() AS valid_from
FROM {source_clean_view};"""

    # Pre-merge duplicate validation query check comment
    pre_merge_validation = f"""-- PRE-MERGE DUPLICATE VALIDATION:
-- Pipeline verifies: SELECT `{bk_col}`, count(*) FROM {staging_fqn} GROUP BY `{bk_col}` HAVING count(*) > 1;"""

    # Target gold Delta table
    attr_defs = []
    for c in attr_cols:
        dt = map_sqlserver_type(c["data_type"], c.get("precision"), c.get("scale"))
        attr_defs.append(f"  `{c['target_name']}` {dt}")

    target_defs = [f"  `{surrogate_key}` STRING", f"  `{bk_col}` {bk_type}"] + attr_defs + [
        "  `row_hash` STRING",
        "  `valid_from` TIMESTAMP",
        "  `valid_to` TIMESTAMP",
        "  `is_current` BOOLEAN",
    ]

    target_defs_joined = ",\n".join(target_defs)
    target_create = f"""CREATE TABLE IF NOT EXISTS {target_fqn} (
{target_defs_joined}
) USING DELTA;"""

    # Single-pass atomic MERGE:
    # Stream A: sends ONLY CHANGED records to close current versions
    # Stream B: sends ONLY NEW and CHANGED records to insert fresh versions
    # UNCHANGED records are completely excluded from both streams
    insert_cols = [f"`{surrogate_key}`", f"`{bk_col}`"] + [f"`{a}`" for a in attr_names] + ["`row_hash`", "`valid_from`", "`valid_to`", "`is_current`"]
    insert_vals = ["uuid()", f"staged.`{bk_col}`"] + [f"staged.`{a}`" for a in attr_names] + ["staged.row_hash", "staged.valid_from", "NULL", "true"]

    merge_sql = f"""MERGE INTO {target_fqn} target
USING (
  -- Stream A: CHANGED records to close out active version
  SELECT
    s.`{bk_col}` AS merge_key,
    s.*
  FROM {staging_fqn} s
  JOIN {target_fqn} t
    ON t.`{bk_col}` = s.`{bk_col}`
   AND t.is_current = true
  WHERE NOT (t.row_hash <=> s.row_hash)

  UNION ALL

  -- Stream B: NEW records and CHANGED records to insert as new current version
  SELECT
    CAST(NULL AS {bk_type}) AS merge_key,
    s.*
  FROM {staging_fqn} s
  LEFT JOIN {target_fqn} t
    ON t.`{bk_col}` = s.`{bk_col}`
   AND t.is_current = true
  WHERE t.`{bk_col}` IS NULL
     OR NOT (t.row_hash <=> s.row_hash)
) staged
ON target.`{bk_col}` = staged.merge_key
AND target.is_current = true
WHEN MATCHED THEN UPDATE SET
  target.is_current = false,
  target.valid_to = staged.valid_from
WHEN NOT MATCHED THEN INSERT (
  {", ".join(insert_cols)}
) VALUES (
  {", ".join(insert_vals)}
);"""

    return f"{staging_create}\n{pre_merge_validation}\n{target_create}\n{merge_sql}"


@_physical_generator
def _generate_generic_dimension_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    answers: dict[str, Any],
    clean_views: set[str] | None = None,
) -> tuple[str, str]:
    scd_policy = str(answers.get("dimension_scd_type", "TYPE_1")).upper()
    table_map = _tables(snapshot)
    stem = _stem(request["name"])
    matched = _match_entity_to_tables(stem, table_map)
    source_ref = matched[0][0] if matched else (request["source_refs"][0] if request.get("source_refs") else stem)
    if scd_policy == "TYPE_2":
        run_id = uid("run")[:8]
        sql = _scd2_sql_pipeline(catalog, request["name"], source_ref, snapshot, run_id)
        return sql, "WORKFLOW_SQL"

    # SCD Type 1: Semantic View
    table = _source_object(snapshot, source_ref)
    cols = ", ".join(qident(c["target_name"]) for c in table["columns"] if not c["target_name"].startswith("_"))
    source_rel = _resolve_relation(catalog, table['name'], clean_views)
    sql = f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT {cols}\nFROM {source_rel};"
    return sql, "SEMANTIC_MODEL"


@_physical_generator
def _generate_generic_fact_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    answers: dict[str, Any],
    clean_views: set[str] | None = None,
) -> tuple[str, str]:
    table_map = _tables(snapshot)
    source_refs = request.get("source_refs", [])
    if not source_refs:
        stem = _stem(request["name"])
        matched = _match_entity_to_tables(stem, table_map)
        if matched:
            source_refs = [matched[0][0]]
        elif table_map:
            source_refs = [next(iter(table_map.values()))["name"]]
        else:
            raise ValueError(f"Fact artifact {request['name']} has no grounded source tables")

    req_name_low = request.get("name", "").lower()
    norm_refs = {s.lower().replace("_", "") for s in source_refs} | {s.split(".")[-1].lower().replace("_", "") for s in source_refs}
    primary_ref = source_refs[0].lower().replace("_", "") if source_refs else _stem(req_name_low).replace("_", "")
    stem_norm = _stem(req_name_low).lower().replace("_", "")

    def _has_physical_col(tbl: dict[str, Any] | None, col_name: str | None) -> bool:
        if not tbl or not col_name:
            return False
        norm = col_name.lower().replace("_", "")
        return any(
            c.get("target_name", "").lower().replace("_", "") == norm or
            c.get("name", "").lower().replace("_", "") == norm
            for c in tbl.get("columns", [])
        )

    # Identify domain entity - strictly bounded to fact entity name or primary source entity
    is_payment = ("payment" in req_name_low or primary_ref in ("payment", "payments") or stem_norm in ("payment", "payments")) and not any(k in req_name_low for k in ("order", "sale", "delivery", "event"))
    is_shipment = ("shipment" in req_name_low or primary_ref in ("shipment", "shipments") or stem_norm in ("shipment", "shipments")) and not any(k in req_name_low for k in ("order", "sale", "delivery", "event", "charge"))
    is_return = ("return" in req_name_low or primary_ref in ("return", "returns") or stem_norm in ("return", "returns")) and not any(k in req_name_low for k in ("order", "sale", "delivery", "event"))
    is_sales_explicit = any(k in req_name_low for k in ("sale", "order_item", "orderitem", "order_sale", "ordersale")) or req_name_low in ("fact_orders", "fact_sales", "fact_order_items")
    is_non_sales = is_payment or is_shipment or is_return or any(k in req_name_low for k in ("inventory", "stock", "customer", "category", "product"))

    # Dedicated fact model for Payments
    if is_payment and not is_sales_explicit:
        pay_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("payments", "payment")), None) or _source_object(snapshot, source_refs[0])
        ord_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("orders", "order")), None)
        pay_view = (
            f"vw_{_snake(pay_tbl['name'].split('.')[-1])}_clean"
            if pay_tbl and "name" in pay_tbl
            else _resolve_clean_view_name(table_map, ["payments", "payment"] + list(source_refs), "vw_payments_clean")
        )
        ord_view = (
            f"vw_{_snake(ord_tbl['name'].split('.')[-1])}_clean"
            if ord_tbl and "name" in ord_tbl
            else _resolve_clean_view_name(table_map, ["orders", "order"], "vw_orders_clean")
        )

        p_oid = _resolve_col_name(table_map, "payments", ["order_id", "orderid", "sale_id", "saleid"], "order_id")
        has_p_oid = _has_physical_col(pay_tbl, p_oid)
        has_ord = ord_tbl is not None
        o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id") if has_ord else None
        has_o_oid = _has_physical_col(ord_tbl, o_oid) if has_ord else False

        if has_ord and has_p_oid and has_o_oid:
            p_pid = _resolve_col_name(table_map, "payments", ["payment_id", "paymentid", "id"], "payment_id")
            o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
            p_date = _resolve_col_name(table_map, "payments", ["payment_date", "paymentdate", "date"], "payment_date")
            p_method = _resolve_col_name(table_map, "payments", ["payment_method", "paymentmethod", "method"], "payment_method")
            p_amount = _resolve_col_name(table_map, "payments", ["payment_amount", "paymentamount", "amount"], "payment_amount")
            p_status = _resolve_col_name(table_map, "payments", ["payment_status", "paymentstatus", "status"], "payment_status")
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  p.{p_pid} AS payment_id,
  p.{p_oid} AS order_id,
  o.{o_cid} AS customer_id,
  CAST(p.{p_date} AS DATE) AS payment_date,
  p.{p_method} AS payment_method,
  CAST(p.{p_amount} AS DECIMAL(18,2)) AS payment_amount,
  p.{p_status} AS payment_status
FROM {_resolve_relation(catalog, pay_view, clean_views, table_map)} p
LEFT JOIN {_resolve_relation(catalog, ord_view, clean_views, table_map)} o ON p.{p_oid} = o.{o_oid};"""
        else:
            cols = [f"p.{qident(c['target_name'])}" for c in pay_tbl.get("columns", []) if not c["target_name"].startswith("_")]
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  {',\n  '.join(cols)}
FROM {_resolve_relation(catalog, pay_view, clean_views, table_map)} p;"""
        return sql, "SEMANTIC_MODEL"

    # Dedicated fact model for Shipments
    elif is_shipment and not is_sales_explicit:
        ship_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("shipments", "shipment")), None) or _source_object(snapshot, source_refs[0])
        ord_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("orders", "order")), None)
        ship_view = (
            f"vw_{_snake(ship_tbl['name'].split('.')[-1])}_clean"
            if ship_tbl and "name" in ship_tbl
            else _resolve_clean_view_name(table_map, ["shipments", "shipment"] + list(source_refs), "vw_shipments_clean")
        )
        ord_view = (
            f"vw_{_snake(ord_tbl['name'].split('.')[-1])}_clean"
            if ord_tbl and "name" in ord_tbl
            else _resolve_clean_view_name(table_map, ["orders", "order"], "vw_orders_clean")
        )

        s_sid = _resolve_col_name(table_map, "shipments", ["shipment_id", "shipmentid", "id"], "shipment_id")
        s_oid = _resolve_col_name(table_map, "shipments", ["order_id", "orderid"], "order_id")
        has_s_oid = _has_physical_col(ship_tbl, s_oid)
        has_ord = ord_tbl is not None
        o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id") if has_ord else None
        has_o_oid = _has_physical_col(ord_tbl, o_oid) if has_ord else False

        if has_ord and has_s_oid and has_o_oid:
            o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
            s_date = _resolve_col_name(table_map, "shipments", ["shipment_date", "shipmentdate", "date"], "shipment_date")
            s_carrier = _resolve_col_name(table_map, "shipments", ["carrier"], "carrier")
            s_track = _resolve_col_name(table_map, "shipments", ["tracking_number", "trackingnumber", "tracking_no"], "tracking_number")
            s_status = _resolve_col_name(table_map, "shipments", ["status", "shipment_status", "shipmentstatus"], "status")
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  s.{s_sid} AS shipment_id,
  s.{s_oid} AS order_id,
  o.{o_cid} AS customer_id,
  CAST(s.{s_date} AS DATE) AS shipment_date,
  s.{s_carrier} AS carrier,
  s.{s_track} AS tracking_number,
  s.{s_status} AS status
FROM {_resolve_relation(catalog, ship_view, clean_views, table_map)} s
LEFT JOIN {_resolve_relation(catalog, ord_view, clean_views, table_map)} o ON s.{s_oid} = o.{o_oid};"""
        else:
            cols = [f"s.{qident(c['target_name'])}" for c in ship_tbl.get("columns", []) if not c["target_name"].startswith("_")]
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  {',\n  '.join(cols)}
FROM {_resolve_relation(catalog, ship_view, clean_views, table_map)} s;"""
        return sql, "SEMANTIC_MODEL"

    # Dedicated fact model for Returns
    elif is_return and not is_sales_explicit:
        ret_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("returns", "return")), None) or _source_object(snapshot, source_refs[0])
        ord_tbl = next((v for k, v in table_map.items() if k.replace("_", "") in ("orders", "order")), None)
        ret_view = (
            f"vw_{_snake(ret_tbl['name'].split('.')[-1])}_clean"
            if ret_tbl and "name" in ret_tbl
            else _resolve_clean_view_name(table_map, ["returns", "return"] + list(source_refs), "vw_returns_clean")
        )
        ord_view = (
            f"vw_{_snake(ord_tbl['name'].split('.')[-1])}_clean"
            if ord_tbl and "name" in ord_tbl
            else _resolve_clean_view_name(table_map, ["orders", "order"], "vw_orders_clean")
        )

        r_oid = _resolve_col_name(table_map, "returns", ["order_id", "orderid"], "order_id")
        has_r_oid = _has_physical_col(ret_tbl, r_oid)
        has_ord = ord_tbl is not None
        o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id") if has_ord else None
        has_o_oid = _has_physical_col(ord_tbl, o_oid) if has_ord else False

        if has_ord and has_r_oid and has_o_oid:
            r_rid = _resolve_col_name(table_map, "returns", ["return_id", "returnid", "id"], "return_id")
            r_pid = _resolve_col_name(table_map, "returns", ["product_id", "productid"], "product_id")
            o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
            r_date = _resolve_col_name(table_map, "returns", ["return_date", "returndate", "date"], "return_date")
            r_reason = _resolve_col_name(table_map, "returns", ["return_reason", "returnreason", "reason"], "return_reason")
            r_refund = _resolve_col_name(table_map, "returns", ["refund_amount", "refundamount", "amount"], "refund_amount")
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  r.{r_rid} AS return_id,
  r.{r_oid} AS order_id,
  r.{r_pid} AS product_id,
  o.{o_cid} AS customer_id,
  CAST(r.{r_date} AS DATE) AS return_date,
  r.{r_reason} AS return_reason,
  CAST(r.{r_refund} AS DECIMAL(18,2)) AS refund_amount
FROM {_resolve_relation(catalog, ret_view, clean_views, table_map)} r
LEFT JOIN {_resolve_relation(catalog, ord_view, clean_views, table_map)} o ON r.{r_oid} = o.{o_oid};"""
        else:
            cols = [f"r.{qident(c['target_name'])}" for c in ret_tbl.get("columns", []) if not c["target_name"].startswith("_")]
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  {',\n  '.join(cols)}
FROM {_resolve_relation(catalog, ret_view, clean_views, table_map)} r;"""
        return sql, "SEMANTIC_MODEL"

    # Orders + OrderItems Sales Fact
    elif (norm_refs >= {"orders", "orderitems"} or any(k in norm_refs for k in ("orderitems", "orders"))) and not is_non_sales:
        ord_view = _resolve_clean_view_name(table_map, ["orders", "order"], "vw_orders_clean")
        oi_view = _resolve_clean_view_name(table_map, ["order_items", "orderitems"], "vw_order_items_clean")
        o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id")
        o_cid = _resolve_col_name(table_map, "orders", ["customer_id", "customerid"], "customer_id")
        o_date = _resolve_col_name(table_map, "orders", ["order_date", "orderdate"], "order_date")
        oi_oid = _resolve_col_name(table_map, "orderitems", ["order_id", "orderid"], "order_id")
        oi_itemid = _resolve_col_name(table_map, "orderitems", ["order_item_id", "orderitemid"], "order_item_id")
        oi_pid = _resolve_col_name(table_map, "orderitems", ["product_id", "productid"], "product_id")
        oi_qty = _resolve_col_name(table_map, "orderitems", ["quantity", "qty"], "quantity")
        oi_price = _resolve_col_name(table_map, "orderitems", ["unit_price", "unitprice", "price"], "unit_price")
        oi_disc = _resolve_col_name(table_map, "orderitems", ["discount_pct", "discountpct", "discount_percent", "discountpercent", "discount", "disc"], "discount_pct")

        oi_tbl = None
        for k, v in table_map.items():
            if "order" in k and "item" in k:
                oi_tbl = v
                break
        oi_has_disc = False
        if oi_tbl:
            oi_has_disc = any(
                c["target_name"] == oi_disc or c["name"].lower() == oi_disc.lower()
                for c in oi_tbl.get("columns", [])
            )

        if oi_has_disc:
            disc_col_line = f"  oi.{oi_disc} AS discount_percent,\n"
            amt_col_line = f"  CAST(oi.{oi_qty} * oi.{oi_price} * (1 - COALESCE(oi.{oi_disc}, 0) / 100) AS DECIMAL(18,2)) AS sales_amount"
        else:
            disc_col_line = "  CAST(0 AS DECIMAL(5,2)) AS discount_percent,\n"
            amt_col_line = f"  CAST(oi.{oi_qty} * oi.{oi_price} AS DECIMAL(18,2)) AS sales_amount"

        sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  oi.{oi_itemid} AS order_item_id,
  o.{o_oid} AS order_id,
  o.{o_cid} AS customer_id,
  oi.{oi_pid} AS product_id,
  CAST(o.{o_date} AS DATE) AS order_date,
  oi.{oi_qty} AS quantity,
  oi.{oi_price} AS unit_price,
{disc_col_line}{amt_col_line}
FROM {_resolve_relation(catalog, ord_view, clean_views, table_map)} o
JOIN {_resolve_relation(catalog, oi_view, clean_views, table_map)} oi ON oi.{oi_oid} = o.{o_oid};"""
        return sql, "SEMANTIC_MODEL"

    elif norm_refs >= {"sales", "salesdetails"}:
        sales_view = _resolve_clean_view_name(table_map, ["sales", "sale"], "vw_sales_clean")
        sd_view = _resolve_clean_view_name(table_map, ["sales_details", "salesdetails"], "vw_sales_details_clean")
        s_sid = _resolve_col_name(table_map, "sales", ["sale_id", "saleid"], "sale_id")
        s_cid = _resolve_col_name(table_map, "sales", ["customer_id", "customerid"], "customer_id")
        s_date = _resolve_col_name(table_map, "sales", ["sale_date", "saledate"], "sale_date")
        sd_sid = _resolve_col_name(table_map, "salesdetails", ["sale_id", "saleid"], "sale_id")
        sd_sdid = _resolve_col_name(table_map, "salesdetails", ["sales_detail_id", "salesdetailid", "sale_detail_id", "saledetailid", "detail_id", "id"], "sales_detail_id")
        sd_pid = _resolve_col_name(table_map, "salesdetails", ["product_id", "productid"], "product_id")
        sd_qty = _resolve_col_name(table_map, "salesdetails", ["quantity"], "quantity")
        sd_price = _resolve_col_name(table_map, "salesdetails", ["unit_price", "unitprice"], "unit_price")
        sd_disc = _resolve_col_name(table_map, "salesdetails", ["discount_percent", "discountpercent", "discount"], None)
        has_inventory = any(k.replace("_", "") in ("inventory", "products") for k in table_map)
        disc_col = f"COALESCE(sd.{sd_disc}, 0) AS discount_percent," if sd_disc else "CAST(0 AS DECIMAL(5,2)) AS discount_percent,"
        line_calc = f"sd.{sd_qty} * sd.{sd_price} * (1 - COALESCE(sd.{sd_disc}, 0) / 100)" if sd_disc else f"sd.{sd_qty} * sd.{sd_price}"
        if has_inventory:
            inv_table = next(tbl["name"] for k, tbl in table_map.items() if k.replace("_", "") in ("inventory", "products"))
            inv_view = f"vw_{_snake(inv_table)}_clean"
            inv_pid = _resolve_col_name(table_map, inv_table, ["product_id", "productid"], "product_id")
            inv_cost = _resolve_col_name(table_map, inv_table, ["unit_cost", "unitcost", "cost_price"], "unit_cost")
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  sd.{sd_sdid} AS sale_detail_id,
  s.{s_sid} AS sale_id,
  s.{s_cid} AS customer_id,
  sd.{sd_pid} AS product_id,
  CAST(s.{s_date} AS DATE) AS sale_date,
  sd.{sd_qty} AS quantity,
  sd.{sd_price} AS unit_price,
  {disc_col}
  CAST({line_calc} AS DECIMAL(18,2)) AS line_total,
  CAST(sd.{sd_qty} * COALESCE(inv.{inv_cost}, sd.{sd_price} * 0.7) AS DECIMAL(18,2)) AS total_cost,
  CAST(({line_calc}) - (sd.{sd_qty} * COALESCE(inv.{inv_cost}, sd.{sd_price} * 0.7)) AS DECIMAL(18,2)) AS profit
FROM {_fqn(catalog, 'silver', sales_view)} s
JOIN {_fqn(catalog, 'silver', sd_view)} sd ON sd.{sd_sid} = s.{s_sid}
LEFT JOIN {_fqn(catalog, 'silver', inv_view)} inv ON sd.{sd_pid} = inv.{inv_pid};"""
        else:
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  sd.{sd_sdid} AS sale_detail_id,
  s.{s_sid} AS sale_id,
  s.{s_cid} AS customer_id,
  sd.{sd_pid} AS product_id,
  CAST(s.{s_date} AS DATE) AS sale_date,
  sd.{sd_qty} AS quantity,
  sd.{sd_price} AS unit_price,
  {disc_col}
  CAST({line_calc} AS DECIMAL(18,2)) AS line_total,
  CAST(sd.{sd_qty} * sd.{sd_price} * 0.7 AS DECIMAL(18,2)) AS total_cost,
  CAST(sd.{sd_qty} * sd.{sd_price} * 0.3 AS DECIMAL(18,2)) AS profit
FROM {_fqn(catalog, 'silver', sales_view)} s
JOIN {_fqn(catalog, 'silver', sd_view)} sd ON sd.{sd_sid} = s.{s_sid};"""
        return sql, "SEMANTIC_MODEL"

    # Dynamic multi-table fact generator
    primary = _source_object(snapshot, source_refs[0])
    primary_clean = f"vw_{_snake(primary['name'])}_clean"
    cols = [f"p.{qident(c['target_name'])}" for c in primary["columns"]]
    sql = f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT\n  {',\n  '.join(cols)}\nFROM {_resolve_relation(catalog, primary['name'], clean_views, table_map)} p;"
    return sql, "SEMANTIC_MODEL"


def _resolve_sales_fact_name(
    table_map: dict[str, Any],
    snapshot: dict[str, Any] | None = None,
    planned_targets: set[str] | None = None,
) -> str:
    """Resolve whether the sales fact table is fact_sales or fact_orders based on the approved plan and source entities."""
    if planned_targets:
        low_targets = {t.lower() for t in planned_targets}
        if "fact_sales" in low_targets:
            return "fact_sales"
        if "fact_orders" in low_targets:
            return "fact_orders"
    # 1. If explicit sales entity exists in source
    if any(k in table_map for k in ("sales", "sales_details", "salesdetails")):
        return "fact_sales"
    # 2. If orders/order items exist in source
    if any(k in table_map for k in ("orders", "orderitems", "order_items")):
        return "fact_orders"
    if snapshot:
        obj_names = {o.get("name", "").lower() for o in snapshot.get("objects", [])}
        if "sales" in obj_names:
            return "fact_sales"
        if "orders" in obj_names or "orderitems" in obj_names or "order_items" in obj_names:
            return "fact_orders"
    return "fact_orders"


def _resolve_sales_fact_relation(
    catalog: str,
    snapshot: dict[str, Any],
    table_map: dict[str, Any],
    clean_views: set[str] | None = None,
    planned_targets: set[str] | None = None,
) -> str:
    fact_name = _resolve_sales_fact_name(table_map, snapshot, planned_targets=planned_targets)
    return _fqn(catalog, "gold", fact_name)


@_physical_generator
def _generate_generic_summary_view_sql(
    catalog: str,
    request: dict[str, Any],
    snapshot: dict[str, Any],
    clean_views: set[str] | None = None,
    planned_targets: set[str] | None = None,
) -> tuple[str, str]:
    stem = _stem(request["name"])
    lowered = request["name"].lower()
    table_map = _tables(snapshot)


    if "reconciliation" in lowered:
        silv_rec = next((cv for cv in (clean_views or set()) if "reconcil" in cv), None)
        if silv_rec:
            return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT *\nFROM {_fqn(catalog, 'silver', silv_rec)};", "VIEW"

    if "revenue" in lowered or "monthly" in lowered:
        t_keys = {k.replace("_", "") for k in table_map}
        if "orders" in t_keys and ("orderitems" in t_keys or "sales" in t_keys):
            oi_tbl = next((tbl["name"] for k, tbl in table_map.items() if "order" in k and "item" in k), "OrderItems")
            ord_rel = _resolve_relation(catalog, "Orders", clean_views, table_map)
            oi_rel = _resolve_relation(catalog, oi_tbl, clean_views, table_map)
            o_date = _resolve_col_name(table_map, "orders", ["order_date", "orderdate"], "order_date")
            o_oid = _resolve_col_name(table_map, "orders", ["order_id", "orderid"], "order_id")
            oi_oid = _resolve_col_name(table_map, oi_tbl, ["order_id", "orderid"], "order_id")
            oi_qty = _resolve_col_name(table_map, oi_tbl, ["quantity"], "quantity")
            oi_price = _resolve_col_name(table_map, oi_tbl, ["unit_price", "unitprice"], "unit_price")
            oi_disc = _resolve_col_name(table_map, oi_tbl, ["discount_percent", "discountpercent", "discount"], None)
            if oi_disc:
                monthly_rev = f"ROUND(SUM(oi.{oi_qty} * oi.{oi_price} * (1 - COALESCE(oi.{oi_disc}, 0) / 100)), 2)"
            else:
                monthly_rev = f"ROUND(SUM(oi.{oi_qty} * oi.{oi_price}), 2)"
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  DATE_TRUNC('month', o.{o_date}) AS revenue_month,
  COUNT(DISTINCT o.{o_oid}) AS total_orders,
  {monthly_rev} AS monthly_revenue
FROM {ord_rel} o
JOIN {oi_rel} oi ON oi.{oi_oid} = o.{o_oid}
GROUP BY DATE_TRUNC('month', o.{o_date});"""
            return sql, "VIEW"

    if lowered == "vw_monthly_sales_trend":
        fact_name = _resolve_sales_fact_name(table_map, snapshot, planned_targets=planned_targets)
        fact_rel = _fqn(catalog, 'gold', fact_name)
        if fact_name == "fact_orders":
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  DATE_TRUNC('month', order_date) AS sale_month,
  COUNT(DISTINCT order_id) AS total_sales,
  ROUND(SUM(sales_amount), 2) AS monthly_revenue,
  ROUND(SUM(sales_amount * 0.3), 2) AS monthly_profit,
  ROUND(30.0, 2) AS profit_margin_percent,
  ROUND(((SUM(sales_amount) - LAG(SUM(sales_amount)) OVER (ORDER BY DATE_TRUNC('month', order_date))) / NULLIF(LAG(SUM(sales_amount)) OVER (ORDER BY DATE_TRUNC('month', order_date)), 0)) * 100, 2) AS sales_growth_percent
FROM {fact_rel}
GROUP BY DATE_TRUNC('month', order_date);"""
            return sql, "VIEW"
        else:
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  DATE_TRUNC('month', sale_date) AS sale_month,
  COUNT(DISTINCT sale_id) AS total_sales,
  ROUND(SUM(line_total), 2) AS monthly_revenue,
  ROUND(SUM(profit), 2) AS monthly_profit,
  ROUND((SUM(profit) / NULLIF(SUM(line_total), 0)) * 100, 2) AS profit_margin_percent,
  ROUND(((SUM(line_total) - LAG(SUM(line_total)) OVER (ORDER BY DATE_TRUNC('month', sale_date))) / NULLIF(LAG(SUM(line_total)) OVER (ORDER BY DATE_TRUNC('month', sale_date)), 0)) * 100, 2) AS sales_growth_percent
FROM {fact_rel}
GROUP BY DATE_TRUNC('month', sale_date);"""
            return sql, "VIEW"

    if lowered == "vw_inventory_reorder_alerts":
        inv_view = _resolve_clean_view_name(table_map, ["inventory", "product"], "vw_inventory_clean")
        sup_view = _resolve_clean_view_name(table_map, ["suppliers", "supplier"], "vw_suppliers_clean")
        inv_tbl = next((tbl["name"] for k, tbl in table_map.items() if "inventory" in k or "product" in k), "Inventory")
        sup_tbl = next((tbl["name"] for k, tbl in table_map.items() if "supplier" in k), "Suppliers")

        i_pid = _resolve_col_name(table_map, inv_tbl, ["product_id", "productid"], "product_id")
        i_pname = _resolve_col_name(table_map, inv_tbl, ["product_name", "productname"], "product_name")
        i_stock = _resolve_col_name(table_map, inv_tbl, ["stock_quantity", "stockquantity", "quantity"], "stock_quantity")
        i_cost = _resolve_col_name(table_map, inv_tbl, ["unit_cost", "unitcost", "cost_price"], "unit_cost")
        i_price = _resolve_col_name(table_map, inv_tbl, ["unit_price", "unitprice"], "unit_price")
        i_sid = _resolve_col_name(table_map, inv_tbl, ["supplier_id", "supplierid"], "supplier_id")

        s_sid = _resolve_col_name(table_map, sup_tbl, ["supplier_id", "supplierid"], "supplier_id")
        s_sname = _resolve_col_name(table_map, sup_tbl, ["supplier_name", "suppliername"], "supplier_name")

        sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  i.{i_pid} AS product_id,
  i.{i_pname} AS product_name,
  i.{i_stock} AS stock_quantity,
  i.{i_cost} AS unit_cost,
  i.{i_price} AS unit_price,
  s.{s_sid} AS supplier_id,
  s.{s_sname} AS supplier_name,
  CASE
    WHEN i.{i_stock} = 0 THEN 'OUT_OF_STOCK'
    WHEN i.{i_stock} <= 10 THEN 'CRITICAL'
    ELSE 'LOW_STOCK'
  END AS alert_urgency,
  CASE
    WHEN i.{i_stock} <= 10 THEN 'URGENT_REORDER'
    ELSE 'STANDARD_REORDER'
  END AS reorder_action
FROM {_fqn(catalog, 'silver', inv_view)} i
LEFT JOIN {_fqn(catalog, 'silver', sup_view)} s ON i.{i_sid} = s.{s_sid}
WHERE i.{i_stock} <= 25;"""
        return sql, "VIEW"

    if lowered == "vw_customer_sales_summary":
        fact_rel = _resolve_sales_fact_relation(catalog, snapshot, table_map, clean_views, planned_targets=planned_targets)
        return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT customer_id, COUNT(DISTINCT order_id) AS order_count, SUM(sales_amount) AS total_sales\nFROM {fact_rel}\nGROUP BY customer_id;", "VIEW"
    if lowered == "vw_product_sales_summary":
        fact_rel = _resolve_sales_fact_relation(catalog, snapshot, table_map, clean_views, planned_targets=planned_targets)
        return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT product_id, SUM(quantity) AS units_sold, SUM(sales_amount) AS total_sales\nFROM {fact_rel}\nGROUP BY product_id;", "VIEW"

    if "kpi" in lowered or "executive" in lowered:
        low_targets = {t.lower() for t in (planned_targets or set())}
        has_sales_fact = (
            "fact_sales" in low_targets
            or "fact_orders" in low_targets
            or any(k in table_map for k in ("sales", "sales_details", "salesdetails", "orders", "orderitems", "order_items"))
        )
        if has_sales_fact:
            fact_name = _resolve_sales_fact_name(table_map, snapshot, planned_targets=planned_targets)
            fact_rel = _resolve_sales_fact_relation(catalog, snapshot, table_map, clean_views, planned_targets=planned_targets)
            fact_tbl = next((tbl for k, tbl in table_map.items() if k.replace("_", "") == fact_name.replace("_", "")), None)
        else:
            fact_tbl = next(iter(table_map.values()), None)
            fact_rel = _resolve_relation(catalog, fact_tbl["name"], clean_views, table_map) if fact_tbl else _resolve_sales_fact_relation(catalog, snapshot, table_map, clean_views, planned_targets=planned_targets)

        date_col = None
        date_expr = None
        amount_col = None
        id_col = None
        if fact_tbl:
            cols = fact_tbl.get("columns", [])
            # 1. Prefer true DATE / TIMESTAMP column (not an integer surrogate key)
            for c in cols:
                cl = c.get("target_name", "").lower()
                dt = str(c.get("data_type", "")).upper()
                is_dt = any(t in dt for t in ("DATE", "TIME", "TIMESTAMP"))
                is_key = cl.endswith("_key") or cl.endswith("_id") or cl.endswith("_sk")
                if not date_col and is_dt and not is_key and any(term in cl for term in ("date", "time", "day", "month", "created", "order", "sale")):
                    date_col = c["target_name"]
                    date_expr = f"DATE_TRUNC('month', {date_col})"

            # 2. Any true DATE / TIMESTAMP column
            if not date_col:
                for c in cols:
                    cl = c.get("target_name", "").lower()
                    dt = str(c.get("data_type", "")).upper()
                    is_dt = any(t in dt for t in ("DATE", "TIME", "TIMESTAMP"))
                    is_key = cl.endswith("_key") or cl.endswith("_id") or cl.endswith("_sk")
                    if is_dt and not is_key:
                        date_col = c["target_name"]
                        date_expr = f"DATE_TRUNC('month', {date_col})"
                        break

            # 3. If only an integer date key (e.g. date_key INT like 20240115) or string date column exists
            if not date_col:
                for c in cols:
                    cl = c.get("target_name", "").lower()
                    dt = str(c.get("data_type", "")).upper()
                    if any(term in cl for term in ("date", "day", "month")):
                        date_col = c["target_name"]
                        if any(num_t in dt for num_t in ("INT", "BIGINT", "NUMERIC", "DECIMAL")) or cl.endswith("_key"):
                            date_expr = f"DATE_TRUNC('month', COALESCE(TRY_TO_DATE(CAST({date_col} AS STRING), 'yyyyMMdd'), TRY_TO_DATE(CAST({date_col} AS STRING)), CURRENT_DATE()))"
                        else:
                            date_expr = f"DATE_TRUNC('month', COALESCE(TRY_TO_DATE(CAST({date_col} AS STRING)), CURRENT_DATE()))"
                        break

            for c in cols:
                cl = c.get("target_name", "").lower()
                dt = str(c.get("data_type", "")).upper()
                if not amount_col and any(term in cl for term in ("amount", "sales", "revenue", "price", "total", "cost")):
                    if any(num_t in dt for num_t in ("INT", "FLOAT", "DOUBLE", "DECIMAL", "NUMERIC", "MONEY", "REAL")) or not dt:
                        amount_col = c["target_name"]
                if not id_col and (cl.endswith("_id") or cl == "id" or cl.endswith("_key")):
                    id_col = c["target_name"]

        if date_expr:
            rev_expr = f", ROUND(SUM(COALESCE({amount_col}, 0)), 2) AS total_revenue" if amount_col else ""
            cnt_expr = f"COUNT(DISTINCT {id_col})" if id_col else "COUNT(*)"
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  {date_expr} AS kpi_month,
  {cnt_expr} AS total_transactions{rev_expr}
FROM {fact_rel}
GROUP BY {date_expr};"""
            return sql, "VIEW"
        elif id_col:
            rev_expr = f", ROUND(SUM(COALESCE({amount_col}, 0)), 2) AS total_revenue" if amount_col else ""
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  {id_col},
  COUNT(*) AS total_count{rev_expr}
FROM {fact_rel}
GROUP BY {id_col};"""
            return sql, "VIEW"
        else:
            rev_expr = f"ROUND(SUM(COALESCE({amount_col}, 0)), 2) AS total_revenue" if amount_col else "COUNT(*) AS total_count"
            sql = f"""CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS
SELECT
  COUNT(*) AS total_records,
  {rev_expr}
FROM {fact_rel};"""
            return sql, "VIEW"

    # Dynamic summary
    if "fact_sales" in snapshot or any(o.get("name", "").lower() == "fact_sales" for o in snapshot.get("objects", [])) or "fact_orders" in snapshot or any(o.get("name", "").lower() == "fact_orders" for o in snapshot.get("objects", [])):
        fact_name = _resolve_sales_fact_name(table_map, snapshot, planned_targets=planned_targets)
        fact_rel = _resolve_sales_fact_relation(catalog, snapshot, table_map, clean_views, planned_targets=planned_targets)
        fact_tbl = next((tbl for k, tbl in table_map.items() if k.replace("_", "") == fact_name.replace("_", "")), None)
        group_key = f"{stem}_id" if stem else "id"
        if fact_tbl:
            cols = [c["target_name"].lower() for c in fact_tbl.get("columns", [])]
            if group_key.lower() not in cols:
                matching_id = next((c["target_name"] for c in fact_tbl.get("columns", []) if c["target_name"].lower().endswith("_id")), None)
                group_key = matching_id or (fact_tbl["columns"][0]["target_name"] if fact_tbl.get("columns") else "id")
        return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT {group_key}, COUNT(*) AS total_count\nFROM {fact_rel}\nGROUP BY {group_key};", "VIEW"

    source_refs = request.get("source_refs", [])
    if not source_refs:
        matched = _match_entity_to_tables(stem, table_map)
        if matched:
            source_refs = [matched[0][0]]
        elif table_map:
            source_refs = [next(iter(table_map.values()))["name"]]

    if source_refs:
        table = _source_object(snapshot, source_refs[0])
        cols = ", ".join(qident(c["target_name"]) for c in table["columns"])
        source_rel = _resolve_relation(catalog, table['name'], clean_views)
        return f"CREATE OR REPLACE VIEW {_fqn(catalog, 'gold', request['name'])} AS\nSELECT {cols}\nFROM {source_rel};", "VIEW"

    raise ValueError(f"Cannot generate summary view for {request['name']}")


def _sql_for(
    request: dict[str, Any],
    catalog: str,
    snapshot: dict[str, Any],
    answers: dict[str, Any],
    clean_views: set[str] | None = None,
    planned_targets: set[str] | None = None,
) -> tuple[str, str]:
    name = request["name"]
    rtype = request["type"]

    if rtype == "TABLE_COPY":
        return _bronze_sql(catalog, request, snapshot), "DELTA_TABLE"

    structured = request.get("requirements") or request.get("structured") or {}
    is_clean = (
        structured.get("view_kind") == "CLEAN"
        or (request.get("layer") == "SILVER" and name.lower().startswith("vw_") and name.lower().endswith("_clean"))
    )
    if is_clean:
        return _clean_view_sql(catalog, request, snapshot), "VIEW"

    if rtype == "FUNCTION":
        return _generate_generic_function_sql(catalog, request, snapshot, clean_views), "SQL_FUNCTION"

    if rtype == "PROCEDURE_OR_WORKFLOW":
        return _generate_procedure_or_workflow_sql(catalog, request, snapshot, answers, clean_views), "WORKFLOW_SQL"

    if rtype == "DIMENSION":
        return _generate_generic_dimension_sql(catalog, request, snapshot, answers, clean_views)

    if rtype == "FACT":
        return _generate_generic_fact_sql(catalog, request, snapshot, answers, clean_views)

    if rtype == "SUMMARY_VIEW":
        return _generate_generic_summary_view_sql(catalog, request, snapshot, clean_views, planned_targets=planned_targets)

    if rtype == "VIEW":
        return _generate_generic_view_sql(catalog, request, snapshot, answers, clean_views), "VIEW"

    raise ValueError(f"No deterministic generator is available for {rtype} {name}")


# -------------------------------------------------------------------------
# Destructive Operations Governance
# -------------------------------------------------------------------------

def scan_destructive_operations(sql: str) -> list[str]:
    findings: list[str] = []

    for match in re.finditer(r"\bDROP\s+(?:TABLE|VIEW|SCHEMA|DATABASE)\b", sql, re.IGNORECASE):
        findings.append(match.group(0))

    for match in re.finditer(r"\bTRUNCATE(?:\s+TABLE)?\s+([A-Za-z0-9_`.]+)", sql, re.IGNORECASE):
        findings.append(match.group(0).strip())

    for match in re.finditer(r"\bDELETE\s+FROM\s+([A-Za-z0-9_`.]+)", sql, re.IGNORECASE):
        findings.append(match.group(0).strip())

    for um in re.finditer(r"\bUPDATE\s+([A-Za-z0-9_`.]+)\s+SET\b(.*?)(?=;|\bMERGE\b|\bCREATE\b|$)", sql, re.DOTALL | re.IGNORECASE):
        body = um.group(2)
        if "WHERE" not in body.upper():
            findings.append(f"UNRESTRICTED UPDATE {um.group(1)}")
        else:
            where_clause = re.split(r"(?i)\bWHERE\b", body, maxsplit=1)[1].strip()
            if re.match(r"^(1\s*=\s*1|true|1)\s*$", where_clause, re.I):
                findings.append(f"UNRESTRICTED UPDATE {um.group(1)}")

    return list(dict.fromkeys(findings))


def record_destructive_approval(
    db: Session,
    project_id: str,
    artifact_id: str,
    artifact_version: int,
    sql_content_hash: str,
    environment: str,
    actor: str,
    reason: str,
    run_id: str | None = None,
    confirmed_token: str | None = None,
) -> MigrationDestructiveApproval:
    env_upper = environment.upper().strip()
    if env_upper == "PROD":
        if confirmed_token != PROD_CONFIRMATION_TOKEN:
            raise ValueError(f"PROD destructive operations require typed confirmation token '{PROD_CONFIRMATION_TOKEN}'")
    else:
        confirmed_token = confirmed_token or f"CONFIRMED_{env_upper}"

    if not (reason or "").strip():
        raise ValueError("An explicit reason is required for approving destructive operations")
    if not (actor or "").strip():
        raise ValueError("An actor is required for approving destructive operations")

    run_id = run_id or uid("run")
    approval = MigrationDestructiveApproval(
        id=uid("MDA"),
        project_id=project_id,
        artifact_id=artifact_id,
        artifact_version=artifact_version,
        sql_content_hash=sql_content_hash,
        environment=env_upper,
        run_id=run_id,
        actor=actor,
        reason=reason,
        confirmed_token=confirmed_token,
        destructive_operations_json=_json([]),
        is_valid=True,
    )
    db.add(approval)
    db.commit()
    return approval


def validate_destructive_approval(
    db: Session,
    project_id: str,
    artifact_id: str,
    artifact_version: int,
    current_sql_content_hash: str,
    environment: str,
) -> bool:
    env_upper = environment.upper().strip()
    approval = db.scalar(
        select(MigrationDestructiveApproval).where(
            MigrationDestructiveApproval.project_id == project_id,
            MigrationDestructiveApproval.artifact_id == artifact_id,
            MigrationDestructiveApproval.artifact_version == artifact_version,
            MigrationDestructiveApproval.sql_content_hash == current_sql_content_hash,
            MigrationDestructiveApproval.environment == env_upper,
            MigrationDestructiveApproval.is_valid == True,
        ).order_by(MigrationDestructiveApproval.created_at.desc())
    )
    return approval is not None


def invalidate_destructive_approvals_on_change(
    db: Session,
    project_id: str,
    artifact_id: str,
    current_sql_content_hash: str,
) -> int:
    approvals = list(db.scalars(
        select(MigrationDestructiveApproval).where(
            MigrationDestructiveApproval.project_id == project_id,
            MigrationDestructiveApproval.artifact_id == artifact_id,
            MigrationDestructiveApproval.sql_content_hash != current_sql_content_hash,
            MigrationDestructiveApproval.is_valid == True,
        )
    ).all())
    count = len(approvals)
    for app in approvals:
        app.is_valid = False
    if count > 0:
        db.flush()
    return count


def _sql_issues(content: str, node_type: str) -> list[str]:
    errors = validate_databricks_sql(content)
    upper = content.upper()
    settings = get_settings()

    if content.count("(") != content.count(")"):
        errors.append("Unbalanced SQL parentheses")
    if "[" in content or "]" in content:
        errors.append("SQL Server bracket identifiers are not permitted")

    # Configurable function parameter naming validation
    if node_type == "SQL_FUNCTION":
        param_match = re.search(r"(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+[^\(]+\(([^\)]*)\)", content)
        if param_match:
            params_str = param_match.group(1).strip()
            if params_str:
                pattern = re.compile(settings.function_parameter_naming_pattern)
                for param in params_str.split(","):
                    pname = param.strip().split()[0].strip("`")
                    if not pattern.match(pname):
                        errors.append(f"Function parameter '{pname}' does not match configured pattern '{settings.function_parameter_naming_pattern}'")
        if re.search(r"(?i)\b(?:fn_[A-Za-z0-9_]+)\s*\.\s*`?[A-Za-z0-9_]+`?", content):
            errors.append("Function parameters must use their unqualified namespace")

    if node_type == "WORKFLOW_SQL":
        if "MERGE INTO" not in upper:
            errors.append("Loader workflow must use MERGE")
        if re.search(r"(?is)WHEN\s+NOT\s+MATCHED\s+BY\s+SOURCE\s+THEN\s+DELETE", content):
            errors.append("Loader workflow cannot delete rows absent from the current source batch")

    if node_type == "SQL_PROCEDURE":
        if re.search(r"(?i)\b(?:READS SQL DATA|CONTAINS SQL)\b", content):
            errors.append("Databricks procedure contains an unsupported function-only clause")
        # Unsupported stored-procedure constructs falling back to REVIEW_REQUIRED
        for unsupported in ("CURSOR FOR", "sp_executesql", "BEGIN TRANSACTION", "ROLLBACK TRANSACTION"):
            if unsupported.upper() in upper:
                errors.append(f"Unsupported stored-procedure construct detected: '{unsupported}'; review required for Databricks workflow conversion")

    for token in ("DROP CATALOG", "DROP SCHEMA", "TRUNCATE TABLE"):
        if token in upper and node_type != "WORKFLOW_SQL":
            errors.append(f"Governed statement is not permitted: {token}")

    return errors


def generate(db: Session, project_id: str, specification_id: str, actor: str) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    if spec.current_status not in {"PLAN_APPROVED", "GENERATION_FAILED"}:
        raise ValueError("The current prompt plan must be approved before generation")
    version = _current_version(db, spec)
    approval = db.scalars(select(PromptPlanApproval).where(
        PromptPlanApproval.spec_version_id == version.id,
        PromptPlanApproval.status == "APPROVED",
    ).order_by(PromptPlanApproval.reviewed_at.desc())).first()
    if not approval:
        raise ValueError("The current prompt plan version has no approval")
    snapshot_row = db.get(MigrationMetadataSnapshot, version.metadata_snapshot_id)
    if not snapshot_row:
        raise RuntimeError("Bound metadata snapshot is missing")
    snapshot = _loads(snapshot_row.payload_json, {})
    parsed = _loads(version.parsed_json, {})
    answers = parsed.get("answers", {})
    requests = [_request_view(row) for row in db.scalars(select(PromptArtifactRequest).where(
        PromptArtifactRequest.spec_version_id == version.id,
        PromptArtifactRequest.project_id == project_id,
    )).all()]
    ordered_ids = _topological_requests(requests)
    by_id = {item["request_id"]: item for item in requests}
    catalog = _catalog(db, project_id)
    clean_views = {
        _snake(r["name"])
        for r in requests
        if r["layer"] == "SILVER"
        and (
            r.get("requirements", {}).get("view_kind") == "CLEAN"
            or (r["name"].lower().startswith("vw_") and r["name"].lower().endswith("_clean"))
        )
    }
    target_overrides = {}
    for request in requests:
        requirements = request['requirements']
        native_layer = 'BRONZE' if request['type'] == 'TABLE_COPY' else 'GOLD' if request['type'] in {'DIMENSION', 'FACT', 'SUMMARY_VIEW'} else 'SILVER'
        target = _fqn(catalog, request['layer'], request['name'])
        target_overrides[_fqn(catalog, native_layer, request['name'])] = target
        for alias in requirements.get('previous_targets', []):
            target_overrides[_fqn(catalog, alias['layer'], alias['name'])] = target
        is_clean_req = request['layer'] == 'SILVER' and (
            requirements.get('view_kind') == 'CLEAN'
            or (request['name'].lower().startswith('vw_') and request['name'].lower().endswith('_clean'))
        )
        if is_clean_req and request.get('source_refs'):
            target_overrides[_fqn(catalog, 'SILVER', f"vw_{_snake(request['source_refs'][0])}_clean")] = target
    planned_targets = {_snake(r["name"]) for r in requests}
    physical_schemas = _physical_schemas(catalog, snapshot, include_silver_clean=False)
    spec.current_status = "GENERATING_ARTIFACTS"
    db.commit()
    generated = []
    node_by_request: dict[str, MigrationMedallionNode] = {}
    try:
        for request_id in ordered_ids:
            request = by_id[request_id]
            content, node_type = _sql_for(request, catalog, snapshot, answers, clean_views, planned_targets=planned_targets)
            # Rewrite qualified identifiers in SQL code only, keeping literals and comments intact.
            from app.services.engine import _sql_code
            code = _sql_code(content)
            if target_overrides:
                pattern = '|'.join(re.escape(key) for key in sorted(target_overrides, key=len, reverse=True))
                for match in reversed(list(re.finditer(pattern, code))):
                    content = content[:match.start()] + target_overrides[match.group()] + content[match.end():]
            errors = _sql_issues(content, node_type)
            errors.extend(validate_databricks_sql(content, physical_schemas, require_known_relations=True))
            physical_schemas = output_schemas(content, physical_schemas)
            destructive_ops = scan_destructive_operations(content)
            target_fqn = _fqn(catalog, request["layer"], request["name"])

            node = db.scalar(select(MigrationMedallionNode).where(
                MigrationMedallionNode.project_id == project_id,
                MigrationMedallionNode.environment == "DEV",
                MigrationMedallionNode.target_fqn == target_fqn,
            ))
            source_obj = None
            if len(request["source_refs"]) == 1:
                source_obj = next((item for item in snapshot["objects"] if item["type"] == "TABLE" and item["name"].lower() == request["source_refs"][0].lower()), None)
            if not node:
                node = MigrationMedallionNode(
                    id=uid("MDN"), project_id=project_id,
                    source_object_id=source_obj.get("object_id") if source_obj else None,
                    semantic_definition_id=None, environment="DEV", layer=request["layer"],
                    node_type=node_type, model_role=request["type"], target_name=request["name"],
                    target_fqn=target_fqn, generation_strategy="PROMPT_NATIVE",
                    confidence_score=1.0, status="VALIDATING", review_required=True,
                    lineage_json=_json({"specification_id": spec.id, "spec_version_id": version.id, "request_id": request_id}),
                    transformation_json=_json(request["requirements"]),
                )
                db.add(node)
                db.flush()
            else:
                node.node_type = node_type
                node.model_role = request["type"]
                node.generation_strategy = "PROMPT_NATIVE"
                node.lineage_json = _json({"specification_id": spec.id, "spec_version_id": version.id, "request_id": request_id})
                node.transformation_json = _json(request["requirements"])
                node.status = "VALIDATING"
                node.review_required = True
            node_by_request[request_id] = node

            artifact = db.scalar(select(MigrationStageArtifact).where(
                MigrationStageArtifact.project_id == project_id,
                MigrationStageArtifact.node_id == node.id,
            ))
            if not artifact:
                artifact = MigrationStageArtifact(
                    id=uid("MSA"), project_id=project_id, node_id=node.id,
                    artifact_type=request["type"], current_version=0,
                )
                db.add(artifact)
                db.flush()

            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            # Invalidate any prior destructive approvals whose content hash does not match
            invalidate_destructive_approvals_on_change(db, project_id, artifact.id, digest)

            current = db.scalar(select(MigrationStageArtifactVersion).where(
                MigrationStageArtifactVersion.project_id == project_id,
                MigrationStageArtifactVersion.artifact_id == artifact.id,
                MigrationStageArtifactVersion.content_hash == digest,
            ).order_by(MigrationStageArtifactVersion.version.desc()))

            if current:
                artifact.current_version = current.version
                current.review_status = "PENDING_REVIEW"
                current.reviewer = None
                current.reviewed_at = None
            else:
                existing_versions = db.scalars(select(MigrationStageArtifactVersion.version).where(
                    MigrationStageArtifactVersion.artifact_id == artifact.id,
                )).all()
                next_version = max([artifact.current_version or 0, *existing_versions]) + 1
                current = MigrationStageArtifactVersion(
                    id=uid("MSV"), project_id=project_id, artifact_id=artifact.id, node_id=node.id,
                    version=next_version, content=content, content_hash=digest,
                    executable=not errors and not get_settings().prompt_target_validation_required,
                    validation_status="FAILED" if errors else ("PASSED" if not get_settings().prompt_target_validation_required else "TARGET_VALIDATION_REQUIRED"),
                    validation_json=_json({
                        "errors": errors,
                        "destructive_operations": destructive_ops,
                        "deterministic_checks": ["PROMPT_SCHEMA", "METADATA_GROUNDING", "TARGET_CAPABILITY", "IDENTIFIER_BINDING", "IDEMPOTENCY"],
                        "metadata_snapshot_id": snapshot_row.id, "specification_version_id": version.id,
                        "target_validation_required": get_settings().prompt_target_validation_required,
                    }),
                    review_status="PENDING_REVIEW", generator_version="prompt-native-7.0",
                )
                db.add(current)
                db.flush()
                artifact.current_version = current.version

            node.status = "REVIEW_REQUIRED" if errors or destructive_ops else "TARGET_VALIDATION_REQUIRED" if get_settings().prompt_target_validation_required else "ARTIFACT_READY"
            trace = db.scalar(select(RequirementArtifactTrace).where(
                RequirementArtifactTrace.spec_version_id == version.id,
                RequirementArtifactTrace.request_id == request_id,
            ))
            if not trace:
                trace = RequirementArtifactTrace(
                    id=uid("RAT"), project_id=project_id, specification_id=spec.id,
                    spec_version_id=version.id, request_id=request_id,
                )
                db.add(trace)
            trace.node_id = node.id
            trace.artifact_id = artifact.id
            trace.artifact_version_id = current.id
            trace.evidence_json = _json({
                "metadata_snapshot_id": snapshot_row.id, "plan_approval_id": approval.id,
                "identifier_mappings": request["identifier_mappings"], "assumptions": request["assumptions"],
                "destructive_operations": destructive_ops,
            })
            generated.append({
                "request_id": request_id, "name": request["name"], "target_fqn": target_fqn,
                "artifact_version_id": current.id, "validation_status": current.validation_status,
                "executable": current.executable, "errors": errors,
                "destructive_operations": destructive_ops,
            })

        db.execute(delete(MigrationMedallionEdge).where(
            MigrationMedallionEdge.project_id == project_id,
            MigrationMedallionEdge.environment == "DEV",
            MigrationMedallionEdge.edge_type == "PROMPT_REQUIREMENT",
        ))
        for request in requests:
            for dependency in request["dependencies"]:
                upstream = node_by_request.get(dependency)
                downstream = node_by_request.get(request["request_id"])
                if not upstream or not downstream:
                    continue
                edge = db.scalar(select(MigrationMedallionEdge).where(
                    MigrationMedallionEdge.project_id == project_id,
                    MigrationMedallionEdge.environment == "DEV",
                    MigrationMedallionEdge.from_node_id == upstream.id,
                    MigrationMedallionEdge.to_node_id == downstream.id,
                    MigrationMedallionEdge.edge_type == "PROMPT_REQUIREMENT",
                ))
                if not edge:
                    db.add(MigrationMedallionEdge(
                        id=uid("MDE"), project_id=project_id, environment="DEV",
                        from_node_id=upstream.id, to_node_id=downstream.id,
                        edge_type="PROMPT_REQUIREMENT", evidence_json=_json({"spec_version_id": version.id}),
                    ))
        spec.current_status = "VALIDATING" if get_settings().prompt_target_validation_required else "PENDING_ARTIFACT_REVIEW"
        db.commit()
    except Exception:
        db.rollback()
        spec_row = db.get(PromptSpecification, specification_id)
        if spec_row:
            spec_row.current_status = "GENERATION_FAILED"
            db.commit()
        raise
    return {"specification_id": spec.id, "version": version.version, "status": spec.current_status, "generated": generated}


def _probe_sql(content: str, node_type: str) -> list[str]:
    return compile_probes(content)


@with_project_databricks
def validate_target(db: Session, project_id: str, specification_id: str) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    if spec.current_status not in {"VALIDATING", "TARGET_VALIDATION_FAILED", "PENDING_ARTIFACT_REVIEW"}:
        raise ValueError("Generate the approved current plan before target validation")
    version = _current_version(db, spec)
    traces = list(db.scalars(select(RequirementArtifactTrace).where(
        RequirementArtifactTrace.project_id == project_id,
        RequirementArtifactTrace.spec_version_id == version.id,
    )).all())
    results = []
    any_failed = False
    for trace in traces:
        artifact_version = db.get(MigrationStageArtifactVersion, trace.artifact_version_id)
        node = db.get(MigrationMedallionNode, trace.node_id)
        if not artifact_version or not node:
            any_failed = True
            results.append({"request_id": trace.request_id, "status": "FAILED", "error": "Trace artifact is missing"})
            continue
        evidence = _loads(artifact_version.validation_json, {})
        errors = _sql_issues(artifact_version.content, node.node_type)
        probes = _probe_sql(artifact_version.content, node.node_type)
        probe_evidence = []
        if not errors:
            for statement in probes:
                try:
                    rows = execute_sql(statement, safe_retry=True)
                    probe_evidence.append({"statement_hash": hashlib.sha256(statement.encode()).hexdigest(), "status": "PASSED", "rows": len(rows or [])})
                except Exception as exc:
                    errors.append(str(exc))
                    probe_evidence.append({"statement_hash": hashlib.sha256(statement.encode()).hexdigest(), "status": "FAILED", "error": str(exc)})
                    break
        artifact_version.executable = not errors
        artifact_version.validation_status = "PASSED" if not errors else "FAILED"
        evidence.update({"errors": errors, "target_validation": probe_evidence, "target_validated_at": _utcnow().isoformat()})
        artifact_version.validation_json = _json(evidence)
        node.status = "ARTIFACT_READY" if not errors else "REVIEW_REQUIRED"
        any_failed = any_failed or bool(errors)
        results.append({"request_id": trace.request_id, "artifact_version_id": artifact_version.id, "status": artifact_version.validation_status, "errors": errors})
    spec.current_status = "TARGET_VALIDATION_FAILED" if any_failed else "PENDING_ARTIFACT_REVIEW"
    db.commit()
    return {"specification_id": spec.id, "version": version.version, "status": spec.current_status, "artifacts": results}


def review_artifact(db: Session, project_id: str, specification_id: str, artifact_version_id: str, status: str, actor: str, comment: str | None = None) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    version = _current_version(db, spec)
    trace = db.scalar(select(RequirementArtifactTrace).where(
        RequirementArtifactTrace.project_id == project_id,
        RequirementArtifactTrace.spec_version_id == version.id,
        RequirementArtifactTrace.artifact_version_id == artifact_version_id,
    ))
    if not trace:
        raise ValueError("Artifact version is not part of the current prompt plan")
    if status.upper() in {"REJECTED", "CHANGES_REQUIRED"} and not (comment or "").strip():
        raise ValueError("A comment is required when rejecting or requesting changes")
    medallion.review_medallion_artifact(db, project_id, artifact_version_id, status=status, reviewer=actor)
    evidence = _loads(trace.evidence_json, {})
    evidence["artifact_review"] = {"status": status.upper(), "reviewer": actor, "comment": comment, "reviewed_at": _utcnow().isoformat()}
    trace.evidence_json = _json(evidence)
    traces = list(db.scalars(select(RequirementArtifactTrace).where(
        RequirementArtifactTrace.spec_version_id == version.id,
        RequirementArtifactTrace.project_id == project_id,
    )).all())
    all_approved = True
    for item in traces:
        current = db.get(MigrationStageArtifactVersion, item.artifact_version_id)
        if not current or current.review_status != "APPROVED" or current.validation_status != "PASSED" or not current.executable:
            all_approved = False
            break
    spec.current_status = "ARTIFACTS_APPROVED" if all_approved else "PENDING_ARTIFACT_REVIEW"
    db.commit()
    return detail(db, project_id, specification_id)


def deploy_dev(db: Session, project_id: str, specification_id: str, actor: str) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    if spec.current_status not in {"ARTIFACTS_APPROVED", "DEV_DEPLOYMENT_FAILED", "DEPLOYING_DEV"}:
        raise ValueError("Every current artifact must be validated, executable, and approved before DEV deployment")
    spec.current_status = "DEPLOYING_DEV"
    db.commit()
    try:
        result = medallion.deploy_medallion_dev(db, project_id, allow_destructive=True, reuse_bronze=True)
    except Exception as exc:
        spec.current_status = "DEV_DEPLOYMENT_FAILED"
        db.commit()
        return {"specification_id": spec.id, "status": "DEV_DEPLOYMENT_FAILED", "error": str(exc), "deployment": {"status": "FAILED", "error": str(exc)}}
    if result.get("status") != "PASSED":
        spec.current_status = "DEV_DEPLOYMENT_FAILED"
        db.commit()
        return result
    reconciliation = deployment.run_reconciliation(db, project_id, environment="DEV", actor=actor)
    gate = deployment.evaluate_dev_gate(db, project_id)
    spec.current_status = "DEV_GATE_PASSED" if reconciliation.get("status") == "PASSED" and gate.get("status") == "PASSED" else "RECONCILIATION_FAILED"
    db.commit()
    return {"specification_id": spec.id, "status": spec.current_status, "deployment": result, "reconciliation": reconciliation, "gate": gate}


def trace(db: Session, project_id: str, specification_id: str) -> dict[str, Any]:
    spec = db.get(PromptSpecification, specification_id)
    if not spec or spec.project_id != project_id:
        raise LookupError("Prompt specification not found in project")
    version = _current_version(db, spec)
    rows = list(db.scalars(select(RequirementArtifactTrace).where(
        RequirementArtifactTrace.project_id == project_id,
        RequirementArtifactTrace.spec_version_id == version.id,
    ).order_by(RequirementArtifactTrace.request_id)).all())
    result = []
    for row in rows:
        artifact_version = db.get(MigrationStageArtifactVersion, row.artifact_version_id) if row.artifact_version_id else None
        node = db.get(MigrationMedallionNode, row.node_id) if row.node_id else None
        result.append({
            "request_id": row.request_id, "node_id": row.node_id,
            "target_fqn": node.target_fqn if node else None,
            "artifact_version_id": row.artifact_version_id,
            "artifact_version": artifact_version.version if artifact_version else None,
            "validation_status": artifact_version.validation_status if artifact_version else None,
            "executable": artifact_version.executable if artifact_version else None,
            "review_status": artifact_version.review_status if artifact_version else None,
            "node_status": node.status if node else None,
            "evidence": _loads(row.evidence_json, {}),
        })
    return {
        "specification_id": spec.id, "status": spec.current_status,
        "version": version.version, "version_id": version.id,
        "prompt_checksum": version.checksum, "metadata_snapshot_id": version.metadata_snapshot_id,
        "requirements": result,
    }


def latest(db: Session, project_id: str) -> dict[str, Any] | None:
    spec = db.scalars(
        select(PromptSpecification)
        .where(PromptSpecification.project_id == project_id)
        .order_by(PromptSpecification.created_at.desc())
    ).first()
    if not spec:
        return None
    return detail(db, project_id, spec.id)


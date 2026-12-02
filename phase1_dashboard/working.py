"""First-batch working charts. Not official AMCM methodology.

Loan stock, customer-deposit structure, and a working loan-to-deposit
figure are display rules for adopted balance sheets. They are not approved
indicators, not rankings, and not industry totals.

On an adopted statement, a blank amount on a non-parent row is shown as 0.
That zero is a working rule, not a verified zero. A parent blank is not 0:
a parent is a catalogue item that other standard items point at
(``parent_standard_item_id``), or a row whose ``row_type`` is heading or
header. Missing periods and unadopted statements are not 0. A row that is
not on the statement at all is not a blank and is not 0.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from phase1_dashboard.charts import (
    NET_CAPTION,
    _display_amount,
    _esc,
    _one_sided_amount,
    chart_slot,
)
from phase1_dashboard.present import (
    BLANK_AS_ZERO_CAPTION,
    ScopeError,
    _balance_rows,
    both_sides_blank,
    build_coverage,
    candidate_keys,
    is_parent_item,
    project_metadata_compliant,
)
from phase1_dashboard.scope import (
    ADOPTED_NAMES,
    AMCM_KEY,
    BALANCE_SHEET,
    BNU_CANONICAL,
    BUCKETS,
    LOAN_KEY,
    bucket_by_id,
    display_name,
)

NOTICE_FOOTNOTE = BLANK_AS_ZERO_CAPTION
AMCM_FOOTNOTE = (
    "user:AMCM存款 是資產側存放於金管局的款項，不計入客戶存款，"
    "也不進入這個工作定義存貸比的分母。"
)
BNU_FOOTNOTE = (
    "大西洋的存款澳門元金額可以在父項（PATACAS），不在「澳門元」子項。"
    "本圖取父項的澳門元，不把父項和澳門元子項相加。"
)
INCOMPLETE_DEMAND = (
    "活期存款的澳門元子項空白、外幣有金額。這個分量未完成，"
    "不當 0，也不當成完整的客戶存款或存貸比分母。"
)

# (id, label, parent key). Blank non-parent pieces are working zeros.
DEPOSIT_COMPONENTS: tuple[tuple[str, str, str], ...] = (
    ("demand", "活期", "user:活期存款"),
    ("time", "定期", "user:定期存款"),
    ("notice", "通知", "user:通知存款"),
    ("public", "公共機構", "user:公共機構存款"),
)


def _as_component(piece: dict[str, Any], label: str) -> dict[str, Any]:
    shown = {key: value for key, value in piece.items() if key != "pieces"}
    return {**piece, "label": label, "pieces": [shown]}


def _child(parent: str, currency: str) -> str:
    return f"{parent}>{currency}"


def _exact_rows(rows: list[dict[str, Any]], item_key: str) -> list[dict[str, Any]]:
    return [row for row in rows if candidate_keys(row) == [item_key]]


def _usable_row(row: dict[str, Any]) -> bool:
    return bool(row.get("catalogue_current")) and project_metadata_compliant(
        row.get("currency"), row.get("unit_scale")
    )


def _credit_stock(row: dict[str, Any]) -> tuple[int, bool] | None:
    """Credit-normal stock and whether both sides were amounts.

    Customer-deposit lines are credit balances. The working stock is the
    credit amount, or credit minus debit when both sides are amounts.
    """
    sided = _one_sided_amount(row)
    if sided is None:
        return None
    side, minor, _zero, net = sided
    if side == "credit":
        return int(minor), net
    if side == "debit":
        return -int(minor), net
    return 0, net


def _decimal_places(row: dict[str, Any] | None) -> int | None:
    """Valid statement decimal places, or None when the row does not record them.

    NULL is not a number of places and is not treated as 2.
    """
    if row is None:
        return None
    value = row.get("amount_decimal_places")
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 6:
        return value
    return None


def _provenance(row: dict[str, Any] | None, item_key: str) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "mapping_status": None if row is None else row.get("mapping_status"),
        "source_label": item_key if row is None else (row.get("label") or item_key),
    }


def _missing_places(row: dict[str, Any], item_key: str) -> dict[str, Any]:
    return {
        "status": "incomplete",
        "reason": (
            f"{item_key} 的 amount_decimal_places 未記載。"
            "沒有當成 2，也沒有計入客戶存款合計或存貸比。"
        ),
        "minor": None,
        "decimal_places": None,
        "net": False,
        "blank_as_zero": False,
        **_provenance(row, item_key),
    }


def _piece(rows: list[dict[str, Any]], item_key: str) -> dict[str, Any]:
    """One currency piece on an adopted statement.

    A blank non-parent row is a working zero. A blank parent, a dash or
    unreadable state, and a missing row are not zeros.
    """
    matched = _exact_rows(rows, item_key)
    if len(matched) > 1:
        return {"status": "incomplete", "reason": f"{item_key} 有多於一行，未相加。"}
    if len(matched) == 1 and not _usable_row(matched[0]):
        return {
            "status": "incomplete",
            "reason": f"{item_key} 不是現行 MOP、unit_scale 1 的單一候選。沒有換算。",
        }
    row = matched[0] if matched else None
    if row is None:
        return {
            "status": "missing",
            "reason": f"沒有 {item_key}。這不是 0。",
            "minor": None,
            "decimal_places": None,
            **_provenance(None, item_key),
        }
    places = _decimal_places(row)
    stock = _credit_stock(row)
    if stock is None:
        if both_sides_blank(row) and not is_parent_item(row):
            if places is None:
                return _missing_places(row, item_key)
            return {
                "status": "amount",
                "minor": 0,
                "net": False,
                "blank_as_zero": True,
                "decimal_places": places,
                **_provenance(row, item_key),
            }
        if is_parent_item(row) and both_sides_blank(row):
            return {
                "status": "missing",
                "reason": f"{item_key} 是父項，空白不當 0。",
                "minor": None,
                "decimal_places": places,
                **_provenance(row, item_key),
            }
        return {
            "status": "missing",
            "reason": f"{item_key} 沒有可用金額。這不是 0。",
            "minor": None,
            "decimal_places": places,
            **_provenance(row, item_key),
        }
    if places is None:
        return _missing_places(row, item_key)
    minor, net = stock
    return {
        "status": "amount",
        "minor": minor,
        "net": net,
        "blank_as_zero": False,
        "decimal_places": places,
        **_provenance(row, item_key),
    }


def _combine(pieces: list[dict[str, Any]], *, label: str) -> dict[str, Any]:
    base = {"label": label, "pieces": pieces}
    if any(piece["status"] == "incomplete" for piece in pieces):
        reason = next(piece["reason"] for piece in pieces if piece["status"] == "incomplete")
        return {"status": "incomplete", "reason": reason, "minor": None, **base}
    if any(piece["status"] == "missing" for piece in pieces):
        reason = next(piece["reason"] for piece in pieces if piece["status"] == "missing")
        return {"status": "incomplete", "reason": reason, "minor": None, **base}
    places = [piece.get("decimal_places") for piece in pieces]
    if any(place is None for place in places) or len(set(places)) != 1:
        return {
            "status": "incomplete",
            "reason": f"{label} 的 amount_decimal_places 缺失或不一致。沒有相加。",
            "minor": None,
            **base,
        }
    if any(int(piece["minor"]) < 0 for piece in pieces):
        return {
            "status": "incomplete",
            "reason": f"{label} 有負數分量。沒有畫成堆疊，以免比例失真。",
            "minor": None,
            **base,
        }
    return {
        "status": "amount",
        "minor": sum(int(piece["minor"]) for piece in pieces),
        "net": any(piece.get("net") for piece in pieces),
        "blank_as_zero": any(piece.get("blank_as_zero") for piece in pieces),
        "decimal_places": places[0],
        **base,
    }


def deposit_component(
    rows: list[dict[str, Any]],
    *,
    canonical_zh: str,
    parent_key: str,
    label: str,
) -> dict[str, Any]:
    """One deposit type for one entity-date.

    Ordinary layouts add the 澳門元 and 外幣 children and ignore a heading
    parent. 大西洋 keeps the MOP amount on the parent. A blank non-parent
    child is a working zero, so a blank 活期澳門元 can complete the
    component. A blank parent, including a blank 大西洋 parent, is not 0.
    """
    parent = _exact_rows(rows, parent_key)
    mop_key = _child(parent_key, "澳門元")
    fx_key = _child(parent_key, "外幣")
    mop_rows = _exact_rows(rows, mop_key)
    fx_rows = _exact_rows(rows, fx_key)
    if parent_key == "user:公共機構存款" and not mop_rows and not fx_rows:
        return _as_component(_piece(rows, parent_key), label)
    if canonical_zh == BNU_CANONICAL:
        if len(parent) == 1 and _usable_row(parent[0]) and _credit_stock(parent[0]) is not None:
            if mop_rows and any(
                _credit_stock(row) is not None for row in mop_rows if _usable_row(row)
            ):
                return {
                    "status": "incomplete",
                    "label": label,
                    "reason": "大西洋父項與澳門元子項同時有金額，沒有相加。",
                }
        # Parent blank is not a MOP zero. A blank 外幣 child can be a working zero.
        return _combine(
            [_piece(rows, parent_key), _piece(rows, fx_key)],
            label=label,
        )
    if not mop_rows and not fx_rows:
        return _as_component(_piece(rows, parent_key), label)
    # A present child, even a blank one, means the ordinary child layout.
    # Do not fill a blank 澳門元 from the parent or from the 外幣 sibling.
    return _combine(
        [_piece(rows, mop_key), _piece(rows, fx_key)],
        label=label,
    )


def customer_deposits(
    rows: list[dict[str, Any]], *, canonical_zh: str
) -> dict[str, Any]:
    components = [
        deposit_component(
            rows,
            canonical_zh=canonical_zh,
            parent_key=parent,
            label=label,
        )
        for _key, label, parent in DEPOSIT_COMPONENTS
    ]
    amcm_present = any(
        key == AMCM_KEY or str(key).startswith(AMCM_KEY + ">")
        for row in rows
        for key in candidate_keys(row)
    )
    shared = {
        "components": components,
        "minor": None,
        "display": None,
        "decimal_places": None,
        "amcm_excluded": True,
        "amcm_present": amcm_present,
        "blank_as_zero": any(item.get("blank_as_zero") for item in components),
        "net": any(item.get("net") for item in components),
    }
    if any(item["status"] != "amount" for item in components):
        incomplete = next(item for item in components if item["status"] != "amount")
        return {
            "status": "incomplete",
            "reason": incomplete.get("reason") or "客戶存款分量未齊。這不是 0。",
            **shared,
        }
    places = [item.get("decimal_places") for item in components]
    if any(place is None for place in places) or len(set(places)) != 1:
        return {
            "status": "incomplete",
            "reason": (
                "存款分量的 amount_decimal_places 缺失或不一致。"
                "沒有相加，也沒有把 raw minor 當成金額，存貸比未計算。"
            ),
            **shared,
        }
    if any(int(item["minor"]) < 0 for item in components):
        return {
            "status": "incomplete",
            "reason": "客戶存款有負數分量。沒有畫成堆疊，以免比例失真，存貸比未計算。",
            **shared,
        }
    places_used = places[0]
    total = sum(int(item["minor"]) for item in components)
    return {
        "status": "amount",
        "reason": None,
        "minor": total,
        "display": _display_amount(total, places_used),
        "decimal_places": places_used,
        "components": components,
        "amcm_excluded": True,
        "amcm_present": amcm_present,
        "blank_as_zero": shared["blank_as_zero"],
        "net": shared["net"],
    }


def _loan_point(cell: dict[str, Any], rows_by_statement: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    slot = chart_slot(cell, rows_by_statement, LOAN_KEY)
    if not slot.get("included_in_chart") or not slot.get("point"):
        return {
            "status": slot["status"],
            "reason": slot["reason"],
            "minor": None,
            "net": False,
            "side": None,
            "display": None,
        }
    point = slot["point"]
    side = point["side"]
    places = point.get("amount_decimal_places")
    if not isinstance(places, int) or isinstance(places, bool):
        return {
            "status": "decimal_places",
            "reason": "放款的 amount_decimal_places 未記載。沒有畫成金額，也沒有計算存貸比。",
            "minor": None,
            "net": False,
            "side": side,
            "display": None,
        }
    minor = int(point["minor"])
    # Debit-normal stock: debit minus credit. A credit-side balance stays negative.
    if point.get("blank_as_zero"):
        signed = 0
    elif side == "debit":
        signed = minor
    elif side == "credit":
        signed = -minor
    else:
        signed = 0
    return {
        "status": "chart",
        "reason": None,
        "minor": signed,
        "display_minor": minor,
        "display": _display_amount(signed, places),
        "net": bool(point.get("net")),
        "blank_as_zero": bool(point.get("blank_as_zero")),
        "side": side,
        "mapping_status": point.get("mapping_status"),
        "decimal_places": places,
    }


def _gap_slot(entity: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "canonical_zh": entity["canonical_zh"],
        "display_name": display_name(entity["canonical_zh"]),
        "entity_id": entity.get("entity_id"),
        "included": False,
        "reason": reason,
        "minor": None,
    }


def _latest_adopted_balance_date(
    statements: list[dict[str, Any]], window: tuple[str, ...]
) -> str:
    """Most recent date that has an adopted balance sheet, not merely any row.

    ``window[-1]`` can be a date that only has an unadopted statement.
    """
    dates = sorted({
        statement["statement_date"]
        for statement in statements
        if statement.get("statement_date") in window
        and statement.get("canonical_zh") in ADOPTED_NAMES
        and statement.get("statement_type") == BALANCE_SHEET
        and statement.get("statement_status") == "active"
        and statement.get("adopted_statement_extraction_id")
    })
    if dates:
        return dates[-1]
    return window[-1] if window else ""


def build_batch_view(
    *,
    bucket_id: str | None,
    statement_date: str | None,
    entity_id: str | None = None,
    entities: list[dict[str, Any]],
    statements: list[dict[str, Any]],
    rows_by_statement: dict[str, list[dict[str, Any]]],
    coverage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if bucket_id is None:
        bucket_id = "legal"
    bucket = bucket_by_id(bucket_id)
    if bucket is None:
        raise ScopeError("首批圖表只可以選擇一個分組：本地法人、關聯報表，或外地銀行分行。")
    coverage = coverage or build_coverage(
        entities=entities,
        statements=statements,
        rows_by_statement=rows_by_statement,
    )
    window = tuple(coverage["window"])
    if statement_date is not None and statement_date not in window:
        known = "、".join(window) if window else "（已採納名單裡未見結算日）"
        raise ScopeError(f"結算日不在這份資料庫已出現的日期：{known}。不認識：{statement_date}。")
    if statement_date is None:
        statement_date = _latest_adopted_balance_date(statements, window)
    bucket_model = next(item for item in coverage["buckets"] if item["id"] == bucket_id)
    bucket_entities = [
        entity for entity in bucket_model["entities"] if not entity.get("merged")
        and entity.get("registry_status") not in {"merged", "excluded", "retired"}
    ]
    if entity_id and entity_id not in {entity.get("entity_id") for entity in bucket_entities}:
        raise ScopeError("所選機構不在這個分組。")
    selected = None
    if entity_id:
        selected = next(entity for entity in bucket_entities if entity.get("entity_id") == entity_id)
    elif bucket_entities:
        selected = next(
            (entity for entity in bucket_entities if entity.get("entity_id")),
            bucket_entities[0],
        )

    loans: list[dict[str, Any]] = []
    deposits: list[dict[str, Any]] = []
    ratios: list[dict[str, Any]] = []
    for entity in bucket_entities:
        cell = entity["periods"].get(statement_date) or {"kind": "gap", "reason": "沒有報表"}
        if cell.get("kind") != "usable":
            reason = (cell.get("reason") or "沒有已採納報表") + " 這不是 0。"
            loans.append(_gap_slot(entity, reason))
            deposits.append({**_gap_slot(entity, reason), "components": []})
            ratios.append(_gap_slot(entity, reason))
            continue
        rows = _balance_rows(cell, rows_by_statement)
        loan = _loan_point(cell, rows_by_statement)
        loans.append({
            "canonical_zh": entity["canonical_zh"],
            "display_name": display_name(entity["canonical_zh"]),
            "entity_id": entity.get("entity_id"),
            "included": loan["minor"] is not None,
            "reason": loan["reason"],
            "minor": loan["minor"],
            "display": loan["display"],
            "net": loan["net"],
            "blank_as_zero": loan.get("blank_as_zero"),
            "side": loan["side"],
            "mapping_status": loan.get("mapping_status"),
            "decimal_places": loan.get("decimal_places"),
        })
        deposit = customer_deposits(rows, canonical_zh=entity["canonical_zh"])
        deposits.append({
            "canonical_zh": entity["canonical_zh"],
            "display_name": display_name(entity["canonical_zh"]),
            "entity_id": entity.get("entity_id"),
            "included": deposit["status"] == "amount",
            "reason": deposit["reason"],
            "display": deposit.get("display"),
            "minor": deposit["minor"] if deposit["status"] == "amount" else None,
            "components": deposit["components"],
            "blank_as_zero": deposit.get("blank_as_zero"),
            "net": deposit.get("net"),
            "amcm_present": deposit.get("amcm_present"),
            "decimal_places": deposit.get("decimal_places"),
        })
        deposit_ok = deposits[-1]["included"] and deposits[-1]["minor"] not in (None, 0)
        loan_ok = loans[-1]["included"] and loans[-1]["minor"] is not None
        if loan_ok and deposit_ok:
            assert loans[-1]["minor"] is not None and deposits[-1]["minor"] is not None
            ratio = Decimal(loans[-1]["minor"]) / Decimal(deposits[-1]["minor"])
            ratios.append({
                "canonical_zh": entity["canonical_zh"],
                "display_name": display_name(entity["canonical_zh"]),
                "entity_id": entity.get("entity_id"),
                "included": True,
                "reason": None,
                "minor": None,
                "display": f"{ratio:.4f}",
                "ratio": str(ratio),
                "net": bool(loans[-1]["net"] or deposits[-1]["net"]),
                "blank_as_zero": deposits[-1]["blank_as_zero"],
            })
        else:
            if loans[-1]["included"] and deposits[-1]["included"] and deposits[-1]["minor"] == 0:
                reason = "客戶存款工作定義是 0，不算存貸比。"
            elif not deposits[-1]["included"]:
                reason = deposits[-1]["reason"] or "客戶存款未完成，不算存貸比。"
            else:
                reason = loans[-1]["reason"] or "放款未完成，不算存貸比。"
            ratios.append(_gap_slot(entity, reason))

    other_names = [
        name for name in ADOPTED_NAMES if name not in set(bucket["names"])
    ]
    return {
        "bucket": bucket_id,
        "bucket_title": bucket["title"],
        "bucket_rule": bucket["rule"],
        "buckets": [{"id": item["id"], "title": item["title"]} for item in BUCKETS],
        "statement_date": statement_date,
        "window": list(window),
        "date_notes": list(coverage.get("date_notes") or []),
        "entities": [
            {
                "entity_id": entity.get("entity_id"),
                "canonical_zh": entity["canonical_zh"],
                "display_name": display_name(entity["canonical_zh"]),
            }
            for entity in bucket_entities
            if entity.get("entity_id")
        ],
        "selected_entity_id": selected.get("entity_id") if selected else None,
        "selected_entity_name": selected["canonical_zh"] if selected else None,
        "selected_display_name": display_name(selected["canonical_zh"]) if selected else None,
        "loans": loans,
        "loan_svg": _bars(loans, "放款存量工作定義", "不是官方放款，不是淨放款"),
        "deposits": deposits,
        "deposit_svg": _stacked(deposits),
        "ratios": ratios,
        "ratio_svg": _ratio_bars(ratios),
        "coverage": coverage,
        "footnotes": [NOTICE_FOOTNOTE, NET_CAPTION, AMCM_FOOTNOTE, BNU_FOOTNOTE],
        "excluded_from_this_axis": other_names,
        "summed": False,
        "ranked": False,
        "official_ratio": False,
        "financially_validated": False,
        "test_data": False,
    }


def _signed_decimal(display: str) -> Decimal:
    return Decimal(str(display).replace(",", ""))


def _bars(slots: list[dict[str, Any]], title: str, note: str) -> str | None:
    drawn = [slot for slot in slots if slot.get("included") and slot.get("display")]
    if len(drawn) < 1:
        return None
    values = [_signed_decimal(slot["display"]) for slot in drawn]
    low = min([Decimal(0), *values])
    high = max([Decimal(0), *values])
    span = high - low or Decimal(1)
    row_h = 36
    label_w = 120
    plot_w = 360
    width = label_w + plot_w + 160
    height = 36 + len(slots) * row_h + 28
    zero_x = label_w + int((Decimal(0) - low) / span * (plot_w - 8))
    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{_esc(title)}">',
        f'<text x="{label_w}" y="16" class="axis-title">{_esc(title)} · {_esc(note)} · 零線</text>',
        f'<line x1="{zero_x}" y1="22" x2="{zero_x}" y2="{height - 10}" class="axis-line"></line>',
    ]
    for index, slot in enumerate(slots):
        y = 28 + index * row_h
        parts.append(
            f'<text x="8" y="{y + 18}" class="bar-label">'
            f'<title>{_esc(slot["canonical_zh"])}</title>'
            f'{_esc(slot["display_name"])}</text>'
        )
        if not slot.get("included") or not slot.get("display"):
            parts.append(
                f'<text x="{label_w}" y="{y + 18}" class="gap-label">缺口</text>'
            )
            continue
        value = _signed_decimal(slot["display"])
        width_span = max(int(abs(value) / span * (plot_w - 8)), 2) if value != 0 else 2
        x = zero_x if value >= 0 else zero_x - width_span
        net = " · 借貸淨額" if slot.get("net") else ""
        if slot.get("blank_as_zero"):
            net += " · 空白作 0"
        parts.append(
            f'<rect x="{x}" y="{y + 4}" width="{width_span}" height="16" class="bar" '
            f'data-name="{_esc(slot["canonical_zh"])}" data-net="{1 if slot.get("net") else 0}" '
            f'data-sign="{"neg" if value < 0 else "pos"}"></rect>'
        )
        text_x = x + width_span + 8 if value >= 0 else x - 8
        anchor = "start" if value >= 0 else "end"
        parts.append(
            f'<text x="{text_x}" y="{y + 16}" text-anchor="{anchor}" class="bar-value">'
            f'{_esc(str(slot["display"]))}{_esc(net)}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _stacked(slots: list[dict[str, Any]]) -> str | None:
    drawn = [slot for slot in slots if slot.get("included") and slot.get("components")]
    if not drawn:
        return None
    row_h = 36
    label_w = 120
    plot_w = 360
    width = label_w + plot_w + 160
    height = 52 + len(slots) * row_h
    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="客戶存款結構工作定義">',
        f'<text x="{label_w}" y="16" class="axis-title">'
        "客戶存款結構 · 活期／定期／通知／公共機構 · 不是官方客戶存款</text>",
        '<text x="8" y="34" class="axis-note">非子項空白顯示為 0，見圖下說明。父項空白不是 0。</text>',
    ]
    for index, slot in enumerate(slots):
        y = 44 + index * row_h
        parts.append(
            f'<text x="8" y="{y + 18}" class="bar-label">'
            f'<title>{_esc(slot["canonical_zh"])}</title>'
            f'{_esc(slot["display_name"])}</text>'
        )
        if not slot.get("included"):
            parts.append(
                f'<text x="{label_w}" y="{y + 18}" class="gap-label">分量未齊</text>'
            )
            continue
        if any(int(component.get("minor") or 0) < 0 for component in slot["components"]):
            parts.append(
                f'<text x="{label_w}" y="{y + 18}" class="gap-label">負數分量，未畫堆疊</text>'
            )
            continue
        total = Decimal(int(slot["minor"] or 0))
        if total <= 0:
            parts.append(
                f'<text x="{label_w}" y="{y + 18}" class="gap-label">合計不是正數</text>'
            )
            continue
        x = label_w
        for component in slot["components"]:
            minor = Decimal(int(component.get("minor") or 0))
            span = int(minor / total * (plot_w - 8))
            if span <= 0:
                continue
            parts.append(
                f'<rect x="{x}" y="{y + 4}" width="{span}" height="16" class="bar" '
                f'data-component="{_esc(component["label"])}"></rect>'
            )
            x += span
        flag = " · 空白作 0" if slot.get("blank_as_zero") else ""
        net = " · 借貸淨額" if slot.get("net") else ""
        places = slot.get("decimal_places")
        text = (
            _display_amount(int(slot["minor"]), places)
            if isinstance(places, int)
            else ""
        )
        parts.append(
            f'<text x="{label_w + plot_w}" y="{y + 16}" class="bar-value">'
            f'{_esc(text)}{_esc(flag)}{_esc(net)}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _ratio_bars(slots: list[dict[str, Any]]) -> str | None:
    drawn = [slot for slot in slots if slot.get("included") and slot.get("display")]
    if not drawn:
        return None
    values = [Decimal(slot["display"]) for slot in drawn]
    low = min([Decimal(0), *values])
    high = max([Decimal(0), *values])
    span = high - low or Decimal(1)
    row_h = 36
    label_w = 120
    plot_w = 360
    width = label_w + plot_w + 160
    height = 36 + len(slots) * row_h + 36
    zero_x = label_w + int((Decimal(0) - low) / span * (plot_w - 8))
    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="工作定義存貸比，不是金管局官方比率">',
        f'<text x="{label_w}" y="16" class="axis-title">'
        "工作定義存貸比 · 放款 ÷ 客戶存款 · 不是金管局官方存貸比 · 零線</text>",
        f'<line x1="{zero_x}" y1="22" x2="{zero_x}" y2="{height - 28}" class="axis-line"></line>',
    ]
    for index, slot in enumerate(slots):
        y = 28 + index * row_h
        parts.append(
            f'<text x="8" y="{y + 18}" class="bar-label">'
            f'<title>{_esc(slot["canonical_zh"])}</title>'
            f'{_esc(slot["display_name"])}</text>'
        )
        if not slot.get("included"):
            parts.append(
                f'<text x="{label_w}" y="{y + 18}" class="gap-label">未計算</text>'
            )
            continue
        value = Decimal(slot["display"])
        width_span = max(int(abs(value) / span * (plot_w - 8)), 2) if value != 0 else 2
        x = zero_x if value >= 0 else zero_x - width_span
        parts.append(
            f'<rect x="{x}" y="{y + 4}" width="{width_span}" height="16" class="bar" '
            f'data-name="{_esc(slot["canonical_zh"])}" '
            f'data-sign="{"neg" if value < 0 else "pos"}"></rect>'
        )
        text_x = x + width_span + 8 if value >= 0 else x - 8
        anchor = "start" if value >= 0 else "end"
        parts.append(
            f'<text x="{text_x}" y="{y + 16}" text-anchor="{anchor}" class="bar-value">'
            f'{_esc(slot["display"])}</text>'
        )
    parts.append(
        f'<text x="{label_w}" y="{height - 12}" class="axis-note">'
        "沒有排名，沒有行業平均，沒有把三組放在同一軸。</text>"
    )
    parts.append("</svg>")
    return "".join(parts)

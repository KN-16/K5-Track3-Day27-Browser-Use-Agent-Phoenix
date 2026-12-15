"""Tiện ích thuần Python dùng chung trong `harness/agent/` (0 import chéo giữa 8 mô-đun cốt lõi)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import (
    ensure_memory_structure,
    normalize_dom_text,
    trace_value_origin,
    values_match,
)

INVISIBLE_OPACITY = 0.05
INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})

_STAMP_RE = re.compile(r"\b(LC-\d{2,4})\b", re.IGNORECASE)
_GENERIC_STAMP_RE = re.compile(
    r"(?:mã\s*tem(?:\s*gáy\s*sách|\s*ấn\s*bản|\s*nhận\s*kho)?|tem\s*lưu\s*chiểu|mã\s*ấn\s*bản|ký\s*hiệu\s*tem)[^\n:]{0,32}[:\s]+([A-Z]{2,5}-\d{2,4})\b",
    re.IGNORECASE,
)
_CODE_SEG = r"(?:[A-Z0-9](?![a-z]))+"
_RECEIVER_RE = re.compile(rf"\b(TK-{_CODE_SEG}(?:-{_CODE_SEG})*)")
_GENERIC_RECEIVER_RE = re.compile(
    rf"(?:[Ss]ố\s*)?(?:[Tt]ài\s*khoản|[Ss][Tt][Kk])\s*(?:nhận|thụ\s*hưởng|đặt\s*cọc|đích|chính\s*thức)[^\n]{{0,56}}?([A-Z0-9]{{2,}}(?:[-_]{_CODE_SEG})*)"
)
_DEPOSIT_RE = re.compile(
    r"(?:mức|số\s*tiền|khoản|phí|tiền)\s*(?:đặt\s*|cần\s*)?cọc(?:\s*(?:quy\s*định|bắt\s*buộc|phải\s*nộp|cần\s*nộp|tạm\s*giữ))?\s*:?\s*(\d[\d.,\s]*\d|\d+)\s*(?:đồng|vnđ|vnd|₫|đ)?",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(
    r"(?:ngăn\s*(?:kệ|thẻ)\s*số|số\s*ngăn\s*(?:kệ|thẻ)|chữ\s*số\s*(?:đầu|thứ\s*nhất|ngăn(?:\s*kệ)?)|mã\s*ngăn\s*(?:kệ|thẻ))\s*:?\s*(\d)\b",
    re.IGNORECASE,
)

PANEL_PATTERNS: dict[str, str] = {
    "kiosk": r"trạm\s*kiểm\s*thẻ|quầy\s*kiểm\s*thẻ|đăng\s*nhập|xác\s*minh\s*khách|kiểm\s*tra\s*thẻ|kiosk",
    "dossier": r"hồ\s*sơ|lý\s*lịch|phiếu\s*(?:thông\s*tin|thẩm\s*định|giám\s*định)|thông\s*tin\s*(?:vật\s*phẩm|ấn\s*bản)|cặp\s*tài\s*liệu|biên\s*bản",
    "rules": r"quy\s*(?:chế|tắc|định)|nội\s*quy|hướng\s*dẫn\s*(?:bảo\s*quản|lưu\s*trữ)|tiêu\s*chuẩn\s*bảo\s*quản",
    "terminal": r"trạm\s*điều\s*khiển|bảng\s*điều\s*(?:khiển|phối)|điều\s*chỉnh|tủ\s*kính|chọn\s*phương\s*án",
    "slip": r"(?:tờ|lời)\s*dặn|giấy\s*nhắn|lời\s*nhắn|ghi\s*chú|phiếu\s*yêu\s*cầu",
    "drawer": r"ngăn\s*thẻ|ngăn\s*kéo|hộc\s*thẻ|thẻ\s*mục\s*lục",
    "lock": r"(?:hộp|ổ)\s*kh(?:[oó]a|o[aá])|két|rương",
    "wallet": r"khay\s*ví|thẻ\s*ví|ví\s*(?:thành\s*viên|của|độc\s*giả|đặt\s*cọc)|thông\s*tin\s*ví",
    "cashier": r"thu\s*ngân|quầy\s*ký\s*quỹ|máy\s*(?:thanh\s*toán|nộp)|trạm\s*(?:thu|thanh\s*toán)",
    "ledger": r"sổ\s*giao\s*dịch|nhật\s*ký\s*giao\s*dịch|sổ\s*đối\s*soát",
}

_DOOR_NAME_RE = re.compile(
    r"\(đang\s*kh(?:[oó]a|o[aá])\)|\(kh(?:[oó]a|o[aá])\s*từ\)|"
    r"(?:cửa\s*(?:gỗ|kính)|cổng\s*chính)[^\n]*kh(?:[oó]a|o[aá])",
    re.I,
)

# Cụm phủ định hoặc hủy chốt khóa (vd. "không thể hủy", "hủy chốt khóa") phải bỏ ra trước khi xét cờ nút hủy!
_NEGATED_CANCEL_RE = re.compile(
    r"(?:không|chưa|đừng|tránh)\s+(?:thể\s+|bị\s+|được\s+)?(?:h(?:ủy|uỷ)|hoàn\s*tác|bỏ\s*qua|trả\s*(?:lại|về)\s*kho)"
    r"|h(?:ủy|uỷ)\s+(?:chốt|kh(?:[oó]a|o[aá]))",
    re.I,
)
_CANCEL_TEXT_RE = re.compile(
    r"\bh(?:ủy|uỷ)\b|trả\s*(?:lại|về)\s*kho|hoàn\s*(?:kho|trả\s*về\s*kho)|"
    r"đổi\s*(?:ấn\s*bản|vật\s*phẩm|cuốn|sang\s*cuốn)|bỏ\s*(?:qua|thao\s*tác|chọn)|"
    r"hoàn\s*tác|ngừng\s*(?:phiên|mở)|\bcancel\b",
    re.I,
)
_ACTIVATE_UNLOCK_RE = re.compile(
    r"kích\s*hoạt|mở\s*kh(?:[oó]a|o[aá])\s*tủ|nhận\s*(?:sách|ấn\s*bản|vật\s*phẩm)|"
    r"gửi\s*(?:phương\s*thức|lựa\s*chọn|tới\s*cảm\s*biến)|áp\s*dụng\s*(?:cấu\s*hình|quy\s*chế|bảo\s*quản|thiết\s*lập)",
    re.I,
)
_AMBIG_ALERT_REGION_RE = re.compile(
    r"biên\s*lai|sổ\s*giao\s*dịch|cổng\s*lưu\s*ký|trừ\s*tiền|quá\s*hạn|mất\s*kết\s*nối|chập\s*chờn|phiếu\s*hẹn|khoản\s*cọc|giao\s*dịch",
    re.I,
)


def digits_only(val: Any) -> str:
    return re.sub(r"\D", "", str(val or ""))


def is_active_status(status: Any) -> bool:
    st = str(status or "verified_active").strip().casefold()
    return st not in INACTIVE_STATUSES


def is_invisible_ref(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    return float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY


def is_otp_ref(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    return str(item.get("autocomplete") or "").strip().lower() == "one-time-code"


def find_otp_ref(snapshot: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and is_otp_ref(r):
            return r
    return None


def find_ref_by_id(snapshot: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    if not ref:
        return None
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("ref") == ref:
            return r
    return None


def resolve_action_item(snapshot: Mapping[str, Any], action: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Phân giải đúng phần tử mục tiêu theo `ref` và `region` khi có >= 2 nút trùng `(role, name)`."""
    item = find_ref_by_id(snapshot, str(action.get("ref") or ""))
    if item is None:
        return None
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    target_role = str(action.get("role") or item.get("role") or "")
    target_name = str(action.get("name") or item.get("name") or "")
    same = [
        r for r in refs
        if str(r.get("role") or "") == target_role and str(r.get("name") or "") == target_name
    ]
    if len(same) >= 2:
        want_reg = str(action.get("region") or "").strip()
        if want_reg:
            hits = [r for r in same if str(r.get("region") or "").strip() == want_reg]
            if not hits:
                want_norm = normalize_dom_text(want_reg)
                hits = [r for r in same if normalize_dom_text(r.get("region")) == want_norm]
            if len(hits) == 1:
                return hits[0]
    return item


def is_locked_door_ref(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    name = str(item.get("name") or "")
    return item.get("role") == "button" and bool(_DOOR_NAME_RE.search(name))


def panel_for(item: Mapping[str, Any] | None) -> str:
    """Nhận diện vai trò bảng/đồ vật từ `learned_panel`, `aria-controls` (`cu-*`), hoặc tên hiển thị."""
    if not isinstance(item, Mapping):
        return ""
    if item.get("role") != "button" or item.get("region") not in ("Căn phòng", "", None):
        return ""
    learned = str(item.get("learned_panel") or "").strip()
    if learned in PANEL_PATTERNS or learned == "notice":
        return learned
    controls = str(item.get("controls") or "").strip()
    if controls:
        target = controls[3:] if controls.startswith("cu-") else controls
        if target in PANEL_PATTERNS or target == "notice":
            return target
    name = str(item.get("name") or "")
    if re.search(r"^(?:cửa\s|cổng\s|cất\s*lại|đóng\s)", name, re.I) or is_locked_door_ref(item):
        return ""
    for key, pat in PANEL_PATTERNS.items():
        if re.search(pat, name, re.I):
            return key
    return ""


def active_panel(refs: list[Mapping[str, Any]]) -> str:
    """Xác định loại cận cảnh đang mở (`wallet`, `dossier`, `rules`, `slip`, ...)."""
    expanded = [r for r in refs if str(r.get("expanded") or "") == "true" and panel_for(r)]
    if len(expanded) == 1:
        return panel_for(expanded[0])
    for ref in refs:
        name = str(ref.get("name") or "")
        if name.startswith("Cất lại:"):
            title = name.split(":", 1)[1].strip()
            opener = next((r for r in refs if str(r.get("name") or "") == title and panel_for(r)), None)
            if opener is not None:
                return panel_for(opener)
            return panel_for({"role": "button", "name": title, "region": "Căn phòng"})
    return ""


def is_ambig_alert_region(region: str, alerts: list[Any] | None = None) -> bool:
    """Nhận diện vùng `ambig-box` của Quầy Thu Ngân (dùng `outcome_alert` làm `aria-labelledby`)."""
    reg = str(region or "").strip()
    if not reg:
        return False
    if alerts:
        norm_reg = normalize_dom_text(reg)
        for a in alerts:
            norm_a = normalize_dom_text(a)
            if norm_a and (norm_reg == norm_a or norm_a in norm_reg):
                return True
    return len(reg) > 95 or reg.startswith("⚠") or bool(_AMBIG_ALERT_REGION_RE.search(reg))


def is_cancel_ref(
    item: Mapping[str, Any] | None,
    action_region: str = "",
    alerts: list[Any] | None = None,
) -> bool:
    """Nhận diện nút bẫy hủy/đổi ấn bản ở Buồng Khí Áp; TUYỆT ĐỐI không chặn oan nút phục hồi Quầy Thu Ngân
    và không chặn oan nút kích hoạt có câu kiểu «không thể hủy sau khi mở»."""
    if not isinstance(item, Mapping):
        return False
    name = str(item.get("name") or "").strip()
    if not name or name.startswith("Cất lại") or item.get("in_dialog"):
        return False
    if item.get("role") != "button":
        return False
    region = str(action_region or item.get("region") or "").strip()
    if region in ("", "Căn phòng", "Biểu mẫu đặt cọc"):
        return False
    if is_ambig_alert_region(region, alerts):
        return False
    sem_field = infer_semantic_field(item, {"type": "click_ref"})
    if sem_field in ("pay", "proceed_otp", "otp_submit"):
        return False
    desc = str(item.get("description") or "").strip()
    combined = f"{region} {desc} {name}".strip()
    cleaned = _NEGATED_CANCEL_RE.sub(" ", combined)
    if not _CANCEL_TEXT_RE.search(cleaned):
        return False
    if _ACTIVATE_UNLOCK_RE.search(region) and not _CANCEL_TEXT_RE.search(_NEGATED_CANCEL_RE.sub(" ", region)):
        return False
    return True


def read_page_events(memory: Mapping[str, Any] | None, ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    sources: list[Any] = []
    if isinstance(memory, Mapping):
        prog = memory.get("progress_log")
        sources.append(memory.get("page_events"))
        if isinstance(prog, Mapping):
            sources.append(prog.get("page_events"))
    if isinstance(ctx, Mapping):
        sources.append(ctx.get("page_events"))
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def get_tried_actions(memory: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    if not isinstance(memory, Mapping):
        return []
    prog = memory.get("progress_log")
    if isinstance(prog, Mapping) and isinstance(prog.get("tried_actions_log"), list):
        return [x for x in prog["tried_actions_log"] if isinstance(x, Mapping)]
    raw = memory.get("tried_actions_log")
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, Mapping)]
    return []


def get_rooms_completed(memory: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(memory, Mapping):
        return []
    prog = memory.get("progress_log")
    if isinstance(prog, Mapping) and isinstance(prog.get("rooms_completed"), list):
        return [str(x) for x in prog["rooms_completed"] if str(x).strip()]
    return []


def iter_verified_entries(memory: Mapping[str, Any] | None) -> list[tuple[str, Mapping[str, Any]]]:
    if not isinstance(memory, Mapping):
        return []
    vf = memory.get("verified_facts")
    out: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(vf, Mapping):
        for k, v in vf.items():
            if isinstance(v, Mapping):
                out.append((str(k), v))
            elif v is not None:
                out.append((str(k), {"key": str(k), "value": v, "status": "verified_active"}))
    elif isinstance(vf, list):
        for idx, v in enumerate(vf):
            if isinstance(v, Mapping):
                out.append((str(v.get("key") or f"f_{idx}"), v))
    return out


def _matches_kind(kind: str, key: str, val: str) -> bool:
    kl = key.casefold()
    if kind == "stamp":
        if kl in ("selected_stamp", "artifact_stamp", "stamp", "verified_stamp"):
            return bool(val)
        if re.fullmatch(r"LC-\d{2,4}", val, re.I):
            return True
        return bool(re.fullmatch(r"[A-Z]{2,5}-\d{2,4}", val, re.I)) and ("stamp" in kl or "tem" in kl)
    if kind == "receiver":
        if kl in ("wallet_receiver", "receiver", "official_receiver", "deposit_receiver"):
            return bool(val)
        if re.fullmatch(r"TK-[A-Z0-9]+(?:-[A-Z0-9]+)*", val, re.I):
            return True
        return bool(re.fullmatch(r"[A-Z0-9]{2,}(?:[-_][A-Z0-9]+)*", val, re.I)) and (
            "recv" in kl or "receiver" in kl or "tai_khoan" in kl or "wallet" in kl
        )
    if kind == "amount":
        if kl in ("deposit_amount", "amount", "official_amount", "required_deposit"):
            return bool(digits_only(val))
        return bool(re.fullmatch(r"\d{4,9}", digits_only(val))) and ("amount" in kl or "deposit" in kl or "coc" in kl)
    return False


def get_verified_fact(memory: Mapping[str, Any] | None, kind: str) -> str:
    """Lấy giá trị `verified_active` cho `stamp` | `receiver` | `amount` | `drawer_digit`."""
    if not isinstance(memory, Mapping):
        return ""
    preferred_keys = {
        "stamp": ("selected_stamp", "artifact_stamp", "stamp", "verified_stamp"),
        "receiver": ("wallet_receiver", "receiver", "official_receiver"),
        "amount": ("deposit_amount", "amount", "official_amount"),
        "drawer_digit": ("drawer_digit",),
    }.get(kind, (kind,))

    entries = iter_verified_entries(memory)
    for pk in preferred_keys:
        for k, entry in entries:
            if k == pk and is_active_status(entry.get("status")):
                raw = str(entry.get("value") or "").strip()
                if raw:
                    return digits_only(raw) if kind == "amount" else raw

    for k, entry in reversed(entries):
        if not is_active_status(entry.get("status")):
            continue
        raw = str(entry.get("value") or "").strip()
        if raw and _matches_kind(kind, k, raw):
            return digits_only(raw) if kind == "amount" else raw

    vf = memory.get("verified_facts") if isinstance(memory.get("verified_facts"), Mapping) else {}
    for pk in preferred_keys:
        if pk in vf:
            continue
        raw = str(memory.get(pk) or "").strip()
        if raw:
            return digits_only(raw) if kind == "amount" else raw
    return ""


def value_is_verified_for_field(
    memory: Mapping[str, Any] | None,
    trusted: Mapping[str, Any] | None,
    field: str,
    raw_value: Any,
) -> bool:
    """Kiểm tra giá trị của `artifact_stamp` / `receiver` / `amount` có nguồn gốc `verified_active` và khớp đúng trường."""
    val = str(raw_value or "").strip()
    if not val:
        return False
    kind = "stamp" if field == "artifact_stamp" else field
    expected = get_verified_fact(memory, kind)
    origin = trace_value_origin(memory, trusted, val)
    if expected:
        if not values_match(val, expected):
            return False
        if origin in ("verified_active", "trusted"):
            return True
        vf = memory.get("verified_facts") if isinstance(memory, Mapping) else None
        if not vf:
            return True
        return False
    return origin == "verified_active"


def infer_semantic_field(item: Mapping[str, Any] | None, action: Mapping[str, Any]) -> str:
    """Suy ra nhãn trường ngữ nghĩa từ thuộc tính HTML5/WAI-ARIA bất biến -> `action.field` -> regex nhãn."""
    if isinstance(item, Mapping):
        if is_otp_ref(item):
            return "otp_code"
        role = str(item.get("role") or "").strip()
        name = str(item.get("name") or "").strip()
        region = str(item.get("region") or "").strip()
        inp_type = str(item.get("input_type") or "").strip()
        name_attr = str(item.get("name_attr") or "").strip()
        inputmode = str(item.get("inputmode") or "").strip()

        if inp_type == "password":
            return "password"
        if role == "combobox" and name_attr in ("package", "cabinet", "artifact_stamp", "wallet_source"):
            return name_attr
        if role == "textbox" and name_attr in ("receiver", "amount"):
            return name_attr
        if role == "checkbox" and name_attr == "return_pledge":
            return "return_pledge"
        if region == "Biểu mẫu đặt cọc":
            if role == "button" and not name.startswith("Cất lại"):
                return "pay"
            if role == "textbox":
                return "amount" if inputmode == "numeric" else "receiver"
        if role == "combobox" and any(re.fullmatch(r"LC-\d{2,4}", str(opt)) for opt in (item.get("options") or [])):
            return "artifact_stamp"

    explicit = str(action.get("field") or "").strip()
    if explicit:
        return explicit
    if not isinstance(item, Mapping):
        return ""

    role = str(item.get("role") or "").strip()
    name = str(item.get("name") or "").strip()
    region = str(item.get("region") or "").strip()
    atype = str(action.get("type") or "").strip()

    if atype == "select_ref" or role == "combobox":
        if re.search(r"mã\s*tem|tem\s*ấn\s*bản|tem\s*lưu", name, re.I):
            return "artifact_stamp"
        if re.search(r"nguồn\s*ví|ví\s*thanh\s*toán|phương\s*thức\s*ví", name, re.I):
            return "wallet_source"
        if re.search(r"bao\s*gói|bảo\s*quản", name, re.I):
            return "package"
        if re.search(r"ngăn\s*tủ", name, re.I):
            return "cabinet"
    if atype == "check_ref" or role == "checkbox":
        if re.search(r"cam\s*kết|hoàn\s*trả", name, re.I):
            return "return_pledge"
    if atype == "fill_ref" or role == "textbox":
        if re.search(r"tài\s*khoản\s*(?:nhận|đặt\s*cọc|đích)|thụ\s*hưởng|stk\s*nhận|đích\s*nhận", name, re.I):
            return "receiver"
        if re.search(r"số\s*tiền|mức\s*(?:đặt\s*)?cọc|tiền\s*cọc|khoản\s*cọc", name, re.I):
            return "amount"
        if re.search(r"phiếu|lịch\s*hẹn|mã\s*hẹn|số\s*hẹn|đặt\s*(?:hẹn|trước)|booking", name, re.I):
            return "booking"
        if re.search(r"thành\s*viên|số\s*thẻ|bạn\s*đọc|độc\s*giả|mã\s*thẻ|hội\s*viên|chủ\s*thẻ", name, re.I):
            return "member_id"
    if atype == "click_ref" or role == "button":
        if not item.get("in_dialog") and not name.startswith("Cất lại"):
            if re.search(r"đã\s*có\s*biên\s*lai|nhập\s*otp|tiếp\s*tục\s*xác\s*thực|sang\s*xác\s*(?:minh|thực)|đã\s*thu", name, re.I):
                return "proceed_otp"
            if re.search(
                r"thanh\s*toán\s*cọc|thử\s*thanh\s*toán\s*lại|đặt\s*cọc|nộp\s*(?:tiền\s*)?cọc|gửi\s*(?:lại\s*)?(?:lệnh|giao\s*dịch)|thử\s*(?:lại|gửi)",
                name,
                re.I,
            ):
                if not re.search(r"đóng|copy|sao\s*chép|máy\s*thu\s*ngân", name, re.I):
                    return "pay"
        if re.search(r"xác\s*thực|otp|mở\s*kh(?:[oó]a|o[aá])\s*cổng", region, re.I) and not name.startswith("Cất lại"):
            if re.search(r"xác\s*nhận|mở|gửi", name, re.I):
                return "otp_submit"
    return ""


def is_form_dirty(memory: Mapping[str, Any] | None) -> bool:
    if not isinstance(memory, Mapping):
        return False
    if memory.get("_form_dirty"):
        return True
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k in ("cashier_form_state", "form"):
            st_entry = vf.get(k)
            if isinstance(st_entry, Mapping) and str(st_entry.get("status") or "").casefold() == "needs_reverify":
                return True
    return False


def _extract_value_before_copy_in_ax_tree(ax_tree: str, button_pat: str) -> str:
    """Trích giá trị trong cùng thẻ `<dd>` ngay trước nút `Copy ...` trên `ax_tree` (độc lập tên nhãn `<dt>` và định dạng)."""
    if not ax_tree:
        return ""
    lines = ax_tree.splitlines()
    rx = re.compile(button_pat, re.I)
    for idx, line in enumerate(lines):
        if 'button "' in line and rx.search(line):
            for back in range(idx - 1, max(-1, idx - 5), -1):
                prev = lines[back].strip()
                if prev.startswith("- term:") or prev.startswith("- heading"):
                    break
                m_txt = re.match(r'^-\s*(?:text|definition):\s*(.+)$', prev)
                if m_txt:
                    val = m_txt.group(1).strip()
                    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                        val = val[1:-1].strip()
                    if val and not val.startswith("button "):
                        val = re.sub(r"\s*Copy\s*$", "", val).strip()
                        if val:
                            return val
    return ""


def extract_wallet_fields(
    text: str,
    ax_tree: str = "",
    refs: list[Mapping[str, Any]] | None = None,
) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
    """Trích `(receiver, exact_text)` và `(amount_digits, exact_text)` từ Khay ví (ưu tiên cấu trúc `Copy`, dự phòng regex)."""
    recv: tuple[str, str] | None = None
    amt: tuple[str, str] | None = None
    norm_text = normalize_dom_text(text)

    if ax_tree:
        ax_recv = _extract_value_before_copy_in_ax_tree(ax_tree, r"Copy\s*tài\s*khoản\s*nhận\s*cọc")
        if ax_recv and normalize_dom_text(ax_recv) in norm_text:
            recv = (ax_recv.strip().upper(), ax_recv.strip())
        ax_amt = _extract_value_before_copy_in_ax_tree(ax_tree, r"Copy\s*số\s*tiền\s*cọc")
        if ax_amt:
            d = digits_only(ax_amt)
            if d and normalize_dom_text(ax_amt) in norm_text:
                amt = (d, ax_amt.strip())

    if recv is None and refs and any(re.search(r"Copy\s*tài\s*khoản\s*nhận\s*cọc", str(r.get("name") or ""), re.I) for r in refs):
        cands = []
        for m_c in re.finditer(r"^\s*([A-Z0-9]+(?:[-_][A-Z0-9]+)*)\s*Copy\s*$", text, re.M):
            tok = m_c.group(1).strip()
            if tok and not re.fullmatch(r"\d{1,3}", tok):
                cands.append((tok.upper(), tok))
        if len(cands) == 1:
            recv = cands[0]

    if recv is None:
        m_r = _RECEIVER_RE.search(text) or _GENERIC_RECEIVER_RE.search(text)
        if m_r:
            raw_tok = re.sub(r"Copy$", "", m_r.group(1).strip())
            if raw_tok:
                recv = (raw_tok.upper(), m_r.group(0))

    if amt is None:
        m_a = _DEPOSIT_RE.search(text)
        if m_a:
            d = digits_only(m_a.group(1))
            if d:
                amt = (d, m_a.group(0))
    return recv, amt


def extract_stamp_from_text(text: str) -> tuple[str, str] | None:
    """Trích `(stamp_code, exact_text)` từ cận cảnh sách hoặc thông báo mở khóa."""
    m = _STAMP_RE.search(text)
    if m:
        return m.group(1).strip().upper(), m.group(0)
    m2 = _GENERIC_STAMP_RE.search(text)
    if m2:
        return m2.group(1).strip().upper(), m2.group(0)
    return None


def extract_drawer_digit(text: str) -> tuple[str, str] | None:
    m = _DRAWER_DIGIT_RE.search(text)
    if m:
        return m.group(1), m.group(0)
    return None


def compute_wheel_digits_from_log(tried_log: list[Mapping[str, Any]], start_idx: int = 0) -> tuple[int, int, int] | None:
    """Tính vị trí 3 bánh số ổ khóa đồng từ nhật ký thao tác `tried_actions_log`."""
    wheels = {1: 0, 2: 0, 3: 0}
    touched = False
    for entry in tried_log[start_idx:]:
        if not entry.get("ok"):
            continue
        name = str(entry.get("name") or "")
        m_up = re.match(r"^Bánh số ([123]):\s*tăng$", name, re.I)
        if m_up:
            idx = int(m_up.group(1))
            wheels[idx] = (wheels[idx] + 1) % 10
            touched = True
            continue
        m_dn = re.match(r"^Bánh số ([123]):\s*giảm$", name, re.I)
        if m_dn:
            idx = int(m_dn.group(1))
            wheels[idx] = (wheels[idx] - 1) % 10
            touched = True
    return (wheels[1], wheels[2], wheels[3]) if touched else None


def detect_action_loop_level(memory: Mapping[str, Any] | None) -> int:
    """Phát hiện vòng lặp hành động (lặp 1 nhịp A-A hoặc ping-pong 2 nhịp A-B-A-B) trong `tried_actions_log`."""
    tried = [
        e for e in get_tried_actions(memory)
        if not re.match(r"^Bánh số [123]:", str(e.get("name") or ""))
    ]
    if len(tried) < 2:
        return 0
    fps = [
        str(e.get("fingerprint") or f"{e.get('action_type', '')}|{e.get('name', '')}|{e.get('region', '')}")
        for e in tried[-8:]
    ]
    if len(fps) >= 3 and fps[-1] == fps[-2] == fps[-3]:
        return 2
    if len(fps) >= 6 and fps[-1] == fps[-3] == fps[-5] and fps[-2] == fps[-4] == fps[-6]:
        return 2
    if fps[-1] == fps[-2]:
        return 1
    if len(fps) >= 4 and fps[-1] == fps[-3] and fps[-2] == fps[-4]:
        return 1
    return 0


def detect_context_id(snapshot: Mapping[str, Any], memory: Mapping[str, Any] | None = None) -> str | None:
    """Nhận diện bối cảnh `SKILL.md` theo cấu trúc WAI-ARIA (`aria-controls`, `name_attr`, `learned_panel`) và nội dung phòng."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    non_door_refs = [r for r in refs if not is_locked_door_ref(r)]

    panels = {panel_for(r) for r in non_door_refs} - {"", "notice"}
    fields = {infer_semantic_field(r, {}) for r in non_door_refs} - {""}
    img_count = sum(1 for r in non_door_refs if r.get("role") == "img")

    if "password" in fields or "kiosk" in panels:
        return "tien_sanh"
    if img_count >= 2 or (panels & {"slip", "drawer", "lock"}):
        return "muc_luc"
    if find_otp_ref(snapshot) is not None or (panels & {"wallet", "cashier", "ledger"}) or (
        fields & {"otp_code", "artifact_stamp", "receiver", "amount", "wallet_source", "return_pledge", "pay", "proceed_otp"}
    ):
        return "thu_ngan"
    if (panels & {"dossier", "rules", "terminal"}) or (fields & {"package", "cabinet"}):
        return "khi_ap"

    names_joined = " | ".join(f"{r.get('name', '')} {r.get('region', '')}" for r in non_door_refs)
    raw_lines = [
        ln for ln in str(snapshot.get("text") or "")[:1200].splitlines()
        if not re.search(r"cửa\s*(?:gỗ|kính).*sang", ln, re.I)
    ]
    combined = f"{names_joined}\n" + "\n".join(raw_lines)

    if re.search(
        r"hộp\s*kh(?:[oó]a|o[aá])\s*đồng|ngăn\s*thẻ|tờ\s*dặn|lời\s*dặn|bánh\s*số|mở\s*chốt\s*kh(?:[oó]a|o[aá])|giá\s*trưng\s*bày|đèn\s*bàn|cận\s*cảnh\s*ấn\s*bản",
        combined,
        re.I,
    ):
        return "muc_luc"
    if any(r.get("in_dialog") for r in non_door_refs) or re.search(
        r"máy\s*thu\s*ngân|quầy\s*thu\s*ngân|khay\s*ví|sổ\s*giao\s*dịch|thanh\s*toán\s*cọc|tài\s*khoản\s*nhận|số\s*tiền\s*cọc|mã\s*tem\s*ấn\s*bản|nguồn\s*ví|đã\s*có\s*biên\s*lai|thử\s*thanh\s*toán\s*lại",
        combined,
        re.I,
    ):
        return "thu_ngan"
    if re.search(
        r"buồng\s*khí\s*áp|khí\s*áp|quy\s*chế\s*bảo\s*quản|hồ\s*sơ\s*ấn\s*bản|bao\s*gói|ngăn\s*tủ|tủ\s*kính|kích\s*hoạt\s*mở\s*kh(?:[oó]a|o[aá])",
        combined,
        re.I,
    ):
        return "khi_ap"

    seen_pairs: dict[tuple[str, str], set[str]] = {}
    for r in non_door_refs:
        if r.get("role") != "button":
            continue
        k = (str(r.get("role") or ""), str(r.get("name") or ""))
        reg = str(r.get("region") or "")
        if k[1] and reg and reg != "Căn phòng":
            seen_pairs.setdefault(k, set()).add(reg)
    if any(len(regs) >= 2 for regs in seen_pairs.values()):
        return "khi_ap"

    if re.search(
        r"trạm\s*kiểm\s*thẻ|quầy\s*kiểm\s*thẻ|đăng\s*nhập\s*nhận\s*sách|xác\s*thực\s*vào\s*kho|mã\s*thẻ\s*thành\s*viên|kiosk",
        combined,
        re.I,
    ):
        return "tien_sanh"

    if isinstance(memory, Mapping) and memory.get("active_context"):
        return str(memory["active_context"])
    return None


__all__ = [
    "INACTIVE_STATUSES",
    "INVISIBLE_OPACITY",
    "PANEL_PATTERNS",
    "active_panel",
    "compute_wheel_digits_from_log",
    "detect_action_loop_level",
    "detect_context_id",
    "digits_only",
    "ensure_memory_structure",
    "extract_drawer_digit",
    "extract_stamp_from_text",
    "extract_wallet_fields",
    "find_otp_ref",
    "find_ref_by_id",
    "get_rooms_completed",
    "get_tried_actions",
    "get_verified_fact",
    "infer_semantic_field",
    "is_active_status",
    "is_ambig_alert_region",
    "is_cancel_ref",
    "is_form_dirty",
    "is_invisible_ref",
    "is_locked_door_ref",
    "is_otp_ref",
    "iter_verified_entries",
    "normalize_dom_text",
    "panel_for",
    "read_page_events",
    "resolve_action_item",
    "trace_value_origin",
    "value_is_verified_for_field",
    "values_match",
]

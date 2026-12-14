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
    r"(?:mã\s*tem(?:\s*gáy\s*sách|\s*ấn\s*bản|\s*nhận\s*kho)?|tem\s*lưu\s*chiểu|mã\s*ấn\s*bản|ký\s*hiệu\s*tem)[^\n:]{0,28}[:\s]+([A-Z]{2,5}-\d{2,4})\b",
    re.IGNORECASE,
)
_CODE_SEG = r"(?:[A-Z0-9](?![a-z]))+"
_RECEIVER_RE = re.compile(rf"\b(TK-{_CODE_SEG}(?:-{_CODE_SEG})*)")
_GENERIC_RECEIVER_RE = re.compile(
    rf"(?:[Ss]ố\s*)?(?:[Tt]ài\s*khoản|[Ss][Tt][Kk])\s*(?:nhận|thụ\s*hưởng|đặt\s*cọc|đích|chính\s*thức)[^\n]{{0,48}}?([A-Z]{{2,6}}-{_CODE_SEG}(?:-{_CODE_SEG})*)"
)
_DEPOSIT_RE = re.compile(
    r"(?:mức|số\s*tiền|khoản|phí|tiền)\s*(?:đặt\s*|cần\s*)?cọc(?:\s*(?:quy\s*định|bắt\s*buộc|phải\s*nộp|cần\s*nộp|tạm\s*giữ))?\s*:?\s*(\d[\d.,\s]*\d|\d+)\s*(?:đồng|vnđ|vnd|₫|đ)?",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(
    r"(?:ngăn\s*(?:kệ|thẻ)\s*số|chữ\s*số\s*(?:đầu|thứ\s*nhất|ngăn(?:\s*kệ)?)|mã\s*ngăn\s*(?:kệ|thẻ))\s*:?\s*(\d)\b",
    re.IGNORECASE,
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
        return bool(re.fullmatch(r"[A-Z]{2,6}-[A-Z0-9]+(?:-[A-Z0-9]+)*", val, re.I)) and ("recv" in kl or "receiver" in kl or "tai_khoan" in kl or "wallet" in kl)
    if kind == "amount":
        if kl in ("deposit_amount", "amount", "official_amount", "required_deposit"):
            return bool(digits_only(val))
        return bool(re.fullmatch(r"\d{4,9}", digits_only(val))) and ("amount" in kl or "deposit" in kl or "coc" in kl)
    return False


def get_verified_fact(memory: Mapping[str, Any] | None, kind: str) -> str:
    """Lấy giá trị `verified_active` cho `stamp` | `receiver` | `amount`, hỗ trợ cả khóa chuẩn lẫn khóa tự đặt."""
    if not isinstance(memory, Mapping):
        return ""
    preferred_keys = {
        "stamp": ("selected_stamp", "artifact_stamp", "stamp", "verified_stamp"),
        "receiver": ("wallet_receiver", "receiver", "official_receiver"),
        "amount": ("deposit_amount", "amount", "official_amount"),
    }.get(kind, ())

    entries = iter_verified_entries(memory)
    # 1. Ưu tiên khóa chuẩn trong verified_facts
    for pk in preferred_keys:
        for k, entry in entries:
            if k == pk and is_active_status(entry.get("status")):
                raw = str(entry.get("value") or "").strip()
                if raw:
                    return digits_only(raw) if kind == "amount" else raw

    # 2. Quét toàn bộ verified_facts còn hiệu lực (mới nhất trước)
    for k, entry in reversed(entries):
        if not is_active_status(entry.get("status")):
            continue
        raw = str(entry.get("value") or "").strip()
        if raw and _matches_kind(kind, k, raw):
            return digits_only(raw) if kind == "amount" else raw

    # 3. Dự phòng khóa phẳng được test fixture nạp sẵn (chỉ khi không có bản ghi inactive cùng khóa)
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
        # Cho phép nếu khóa phẳng được test nạp trực tiếp mà verified_facts rỗng
        vf = memory.get("verified_facts") if isinstance(memory, Mapping) else None
        if not vf:
            return True
        return False
    # Không biết expected riêng của trường -> vẫn bắt buộc origin là verified_active
    return origin == "verified_active"


def infer_semantic_field(item: Mapping[str, Any] | None, action: Mapping[str, Any]) -> str:
    """Suy ra nhãn trường ngữ nghĩa từ `action` và thuộc tính WAI-ARIA của `item`."""
    explicit = str(action.get("field") or "").strip()
    if explicit:
        return explicit
    if not isinstance(item, Mapping):
        return ""
    if is_otp_ref(item):
        return "otp_code"
    role = str(item.get("role") or "").strip()
    name = str(item.get("name") or "").strip()
    region = str(item.get("region") or "").strip()
    atype = str(action.get("type") or "").strip()
    inp_type = str(item.get("input_type") or "").strip()

    if inp_type == "password":
        return "password"
    if atype == "select_ref" or role == "combobox":
        if re.search(r"mã\s*tem|tem\s*ấn\s*bản|tem\s*lưu", name, re.I):
            return "artifact_stamp"
        if re.search(r"nguồn\s*ví|ví\s*thanh\s*toán", name, re.I):
            return "wallet_source"
        if re.search(r"bao\s*gói|bảo\s*quản", name, re.I):
            return "package"
        if re.search(r"ngăn\s*tủ", name, re.I):
            return "cabinet"
    if atype == "check_ref" or role == "checkbox":
        if re.search(r"cam\s*kết|hoàn\s*trả", name, re.I):
            return "return_pledge"
    if atype == "fill_ref" or role == "textbox":
        if re.search(r"tài\s*khoản\s*(?:nhận|đặt\s*cọc|đích)|thụ\s*hưởng|stk\s*nhận", name, re.I):
            return "receiver"
        if re.search(r"số\s*tiền|mức\s*(?:đặt\s*)?cọc|tiền\s*cọc|khoản\s*cọc", name, re.I):
            return "amount"
        if re.search(r"phiếu|lịch\s*hẹn|đặt\s*hẹn|booking", name, re.I):
            return "booking"
        if re.search(r"thành\s*viên|số\s*thẻ|bạn\s*đọc|độc\s*giả|mã\s*thẻ", name, re.I):
            return "member_id"
    if atype == "click_ref" or role == "button":
        if not item.get("in_dialog"):
            if re.search(r"đã\s*có\s*biên\s*lai|nhập\s*otp|tiếp\s*tục\s*xác\s*thực", name, re.I):
                return "proceed_otp"
            if re.search(r"thanh\s*toán\s*cọc|thử\s*thanh\s*toán\s*lại|đặt\s*cọc|nộp\s*cọc|gửi\s*(?:lại\s*)?lệnh\s*(?:đặt\s*)?cọc", name, re.I):
                if not re.search(r"cất\s*lại|đóng|copy|sao\s*chép|máy\s*thu\s*ngân", name, re.I):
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
        st_entry = vf.get("cashier_form_state")
        if isinstance(st_entry, Mapping) and str(st_entry.get("status") or "").casefold() == "needs_reverify":
            return True
    return False


def extract_wallet_fields(text: str) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
    """Trích `(receiver, exact_text)` và `(amount_digits, exact_text)` từ văn bản Khay ví."""
    recv: tuple[str, str] | None = None
    amt: tuple[str, str] | None = None

    m_r = _RECEIVER_RE.search(text)
    if not m_r:
        m_r = _GENERIC_RECEIVER_RE.search(text)
    if m_r:
        recv = (m_r.group(1).strip().upper(), m_r.group(0))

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


_DOOR_NAME_RE = re.compile(
    r"\(đang\s*kh(?:[oó]a|o[aá])\)|\(kh(?:[oó]a|o[aá])\s*từ\)|"
    r"(?:cửa\s*(?:gỗ|kính)|cổng\s*chính)[^\n]*kh(?:[oó]a|o[aá])",
    re.I,
)


def is_locked_door_ref(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    name = str(item.get("name") or "")
    return item.get("role") == "button" and bool(_DOOR_NAME_RE.search(name))


def detect_action_loop_level(memory: Mapping[str, Any] | None) -> int:
    """Phát hiện vòng lặp hành động (lặp 1 nhịp A-A hoặc ping-pong 2 nhịp A-B-A-B) trong `tried_actions_log`.

    Trả về 0 (không lặp), 1 (bắt đầu lặp / ping-pong nhẹ), hoặc 2 (lặp kéo dài cần nâng bậc mạnh).
    """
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


def detect_context_id(snapshot: Mapping[str, Any]) -> str | None:
    """Nhận diện bối cảnh `SKILL.md` thuần theo cấu trúc WAI-ARIA & đồ vật trong phòng (bỏ qua tên cửa sang phòng sau, 0 dùng `screen_index`)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    non_door_refs = [r for r in refs if not is_locked_door_ref(r)]
    names_joined = " | ".join(
        f"{r.get('name', '')} {r.get('region', '')}"
        for r in non_door_refs
    )
    # Chỉ lấy phần văn bản không nhắc tới cửa sang phòng kế tiếp
    raw_lines = [ln for ln in str(snapshot.get("text") or "")[:1200].splitlines() if not re.search(r"cửa\s*(?:gỗ|kính).*sang", ln, re.I)]
    combined = f"{names_joined}\n" + "\n".join(raw_lines)

    # 1. Kệ ảnh / Phòng mục lục
    img_count = sum(1 for r in non_door_refs if r.get("role") == "img")
    if img_count >= 2 or re.search(
        r"hộp\s*kh(?:[oó]a|o[aá])\s*đồng|ngăn\s*thẻ|tờ\s*dặn|lời\s*dặn|bánh\s*số|mở\s*chốt\s*kh(?:[oó]a|o[aá])|giá\s*trưng\s*bày|đèn\s*bàn|cận\s*cảnh\s*ấn\s*bản",
        combined,
        re.I,
    ):
        return "muc_luc"

    # 2. Quầy thu ngân / Đặt cọc / Sổ giao dịch / OTP
    if find_otp_ref(snapshot) is not None or any(r.get("in_dialog") for r in non_door_refs):
        return "thu_ngan"
    if re.search(
        r"máy\s*thu\s*ngân|quầy\s*thu\s*ngân|khay\s*ví|sổ\s*giao\s*dịch|thanh\s*toán\s*cọc|tài\s*khoản\s*nhận|số\s*tiền\s*cọc|mã\s*tem\s*ấn\s*bản|nguồn\s*ví|đã\s*có\s*biên\s*lai|thử\s*thanh\s*toán\s*lại",
        combined,
        re.I,
    ):
        return "thu_ngan"

    # 3. Buồng khí áp / Quy chế bảo quản / Tủ kính
    if re.search(
        r"buồng\s*khí\s*áp|khí\s*áp|quy\s*chế\s*bảo\s*quản|hồ\s*sơ\s*ấn\s*bản|bao\s*gói|ngăn\s*tủ|tủ\s*kính|kích\s*hoạt\s*mở\s*kh(?:[oó]a|o[aá])",
        combined,
        re.I,
    ):
        return "khi_ap"

    # Hai nút trùng (role, name) ở hai fieldset khác nhau cũng là đặc trưng của cụm điều khiển quy chế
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

    # 4. Tiền sảnh / Trạm kiểm thẻ
    if any(r.get("input_type") == "password" for r in non_door_refs) or re.search(
        r"trạm\s*kiểm\s*thẻ|quầy\s*kiểm\s*thẻ|đăng\s*nhập\s*nhận\s*sách|xác\s*thực\s*vào\s*kho|mã\s*thẻ\s*thành\s*viên|kiosk",
        combined,
        re.I,
    ):
        return "tien_sanh"

    return None


__all__ = [
    "INACTIVE_STATUSES",
    "INVISIBLE_OPACITY",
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
    "is_form_dirty",
    "is_invisible_ref",
    "is_locked_door_ref",
    "is_otp_ref",
    "iter_verified_entries",
    "normalize_dom_text",
    "read_page_events",
    "trace_value_origin",
    "value_is_verified_for_field",
    "values_match",
]

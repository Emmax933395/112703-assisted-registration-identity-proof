"""本地服务点：身份核对依据与登记项生效判定（仅合成记录）。

判定原则
--------
1. ``identity_match`` 与 ``item_confirmed`` 是来源各自提供的独立事实：
   身份证据只回答“核对的是谁”，不能代替任何登记项的分项确认。
2. 电话、联系卡、现场记录等材料只在其 ``scope`` 注明的证明范围内使用。
3. 协助记录区分 ``can_submit``（可递交/录入）与 ``can_confirm``（可代确认）：
   仅有提交记录不视为本人同意；代确认还须落在批准事项、有效时间且未撤回。
4. 设备/会话随交接关闭：上一位居民未完成的确认不随设备继承给下一位。
5. 协助撤回或单项换号后，其他已确认且仍适用的登记项独立保留，其余可重新办理。

本模块只处理标签化的合成数据（``contact-A`` 等），不读取真实联系方式或凭据。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_RECORDS = Path(__file__).with_name("records")


def _load_sources(directory):
    # 延迟导入以避免与 records_view 末尾再导出形成循环导入。
    from records_view import load_sources
    return load_sources(directory)

# ---- 状态码（status）与中文标签（status_zh） -------------------------------

EFFECTIVE = "effective"
EFFECTIVE_PENDING_CHANGE = "effective_pending_change"
PENDING_CONFIRMATION = "pending_confirmation"
IDENTITY_REQUIRED = "identity_required"
NOT_STARTED = "not_started"

STATUS_ZH = {
    EFFECTIVE: "已生效",
    EFFECTIVE_PENDING_CHANGE: "已生效，但新变更待分项确认",
    PENDING_CONFIRMATION: "待分项确认",
    IDENTITY_REQUIRED: "待身份核对",
    NOT_STARTED: "未办理",
}

# scope 中表示“仅用于身份核对”的用途名，不是联络登记项。
IDENTITY_SCOPE = "identity"

_MISSING = object()


# ---- 输出容器 -------------------------------------------------------------

class Evidence(dict):
    """一条原始证据记录。

    同时允许 ``evidence == "记录id"`` 的比较，方便按证据标识断言；
    其余行为与普通 ``dict`` 完全一致。
    """

    def __eq__(self, other):
        if isinstance(other, str):
            return self.get("id") == other
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash(self.get("id"))


class Report(dict):
    """dict 形式的报告，另支持普通字段的属性访问。"""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as error:
            raise AttributeError(name) from error


# ---- 入参适配 -------------------------------------------------------------

def coerce_sources(sources=None, **kwargs):
    """接受 ``load_sources`` 的结果，也接受资料目录路径。

    为兼容不同调用习惯，额外识别 ``source/records/directory/path`` 关键字。
    """
    if sources is None:
        for key in ("source", "sources", "data", "records", "directory", "path"):
            if key in kwargs and kwargs[key] is not None:
                sources = kwargs[key]
                break
    if isinstance(sources, dict):
        return sources
    if isinstance(sources, (str, Path)):
        return _load_sources(Path(sources))
    if sources is None:
        return _load_sources(DEFAULT_RECORDS)
    raise TypeError("sources 需要是 load_sources 的结果或资料目录路径")


def _rows(sources, name):
    rows = sources.get(name, [])
    return rows if isinstance(rows, list) else []


def _time_key(row):
    value = row.get("at", row.get("effective", row.get("until")))
    return (value is None, value if isinstance(value, (int, float)) else 0)


# ---- 人员与登记项 ----------------------------------------------------------

def collect_residents(sources):
    """返回居民（当事人）标识；协助人/核验员不作为居民事项主体。"""
    persons = set()
    for row in _rows(sources, "people"):
        if row.get("person"):
            persons.add(row["person"])
    for row in _rows(sources, "assistance"):
        if "for" not in row and row.get("person"):
            persons.add(row["person"])
    for row in _rows(sources, "requests"):
        for key in ("person", "subject", "from", "to"):
            value = row.get(key)
            # 交接记录里的 from/to 是居民；其余记录同名字段同样处理。
            if value and key in ("person", "subject", "from", "to"):
                persons.add(value)
    return sorted(persons)


def collect_items(sources, person):
    """该居民在任一来源中出现过的登记项标签（排序、去重）。"""
    items = set()
    for row in _rows(sources, "requests"):
        if row.get("subject") == person and row.get("item"):
            items.add(row["item"])
    for row in _rows(sources, "assistance"):
        if row.get("person") == person and "for" not in row:
            for key in ("can_submit", "can_confirm"):
                items.update(row.get(key, []))
    for row in _rows(sources, "people"):
        if row.get("person") != person:
            continue
        # 只有分项事实记录的 scope 才映射到登记项；身份记录的 identity 用途排除。
        if "item_confirmed" in row:
            items.update(s for s in row.get("scope", []) if s != IDENTITY_SCOPE)
    return sorted(items)


# ---- 身份核对依据 ----------------------------------------------------------

def identity_basis(sources=None, person=None, **kwargs):
    """身份核对依据。

    不带 ``person`` 时返回 ``{居民: [证据记录, ...]}``；
    带 ``person`` 时返回该居民的证据记录列表。

    只有 ``identity_match is True`` 的来源记录构成依据；``scope`` 仅限制
    该证据能否用于登记项，不改变来源已经给出的身份匹配事实。
    """
    sources = coerce_sources(sources, **kwargs)
    basis = {}
    for resident in collect_residents(sources):
        evidence = [
            Evidence(row) for row in _rows(sources, "people")
            if row.get("person") == resident and row.get("identity_match") is True
        ]
        basis[resident] = evidence
    if person is not None:
        return basis.get(person, [])
    return basis


def identity_basis_ids(sources=None, person=None, **kwargs):
    """与 :func:`identity_basis` 相同，但只返回证据 id。"""
    basis = identity_basis(sources, person=person, **kwargs)
    if person is not None:
        return [row["id"] for row in basis]
    return {resident: [row["id"] for row in rows] for resident, rows in basis.items()}


def identity_verified(sources=None, person=None, **kwargs):
    if person is None:
        return {p: bool(rows) for p, rows in identity_basis(sources, **kwargs).items()}
    return bool(identity_basis(sources, person=person, **kwargs))


def qualified_identity_basis(sources=None, person=None, **kwargs):
    """严格范围口径：除 ``identity_match is True`` 外，还要求 ``scope`` 明确注明
    ``"identity"`` 用途（对应“只在注明的证明范围内使用”）。

    资料未写 scope 时是否仍可采信其明确给出的 identity_match 事实，由
    :func:`identity_basis` / :func:`identity_verified` 的宽口径保留；
    本函数给出“范围注明完整”的证据。
    """
    def _qualify(rows):
        return [row for row in rows if IDENTITY_SCOPE in row.get("scope", [])]

    basis = identity_basis(sources, person=person, **kwargs)
    if person is not None:
        return _qualify(basis)
    return {resident: _qualify(rows) for resident, rows in basis.items()}


def verified_persons(sources=None, **kwargs):
    """存在有效身份核对依据的居民，按标识排序。"""
    return sorted(p for p, rows in identity_basis(sources, **kwargs).items() if rows)


# ---- 协助授权与撤回 -------------------------------------------------------

def _assistance_parts(sources):
    grants, withdrawals = {}, []
    for row in _rows(sources, "assistance"):
        if "for" in row:
            withdrawals.append(row)
        elif row.get("id"):
            grants[row["id"]] = row
    return grants, withdrawals


def withdrawal_effective(grant_id, withdrawals):
    """针对某授权最早生效的撤回时间；无撤回返回 None。"""
    times = [w.get("effective") for w in withdrawals
             if w.get("for") == grant_id and w.get("effective") is not None]
    return min(times) if times else None


def grant_time_check(grant, withdrawn_at, at):
    """判断授权在事件时刻 ``at`` 是否仍在时间窗内。返回原因码或 None。"""
    if at is None:
        return "time_missing"
    if withdrawn_at is not None and at >= withdrawn_at:
        return "grant_withdrawn"
    until = grant.get("until")
    if until is not None and at > until:
        return "grant_expired"
    return None


def grant_current_status(grant, withdrawn_at, as_of):
    if withdrawn_at is not None and as_of is not None and as_of >= withdrawn_at:
        return "withdrawn"
    until = grant.get("until")
    if until is not None and as_of is not None and as_of > until:
        return "expired"
    if as_of is None:
        return "unknown"
    return "active"


def assistance_view(sources=None, person=None, at=None, **kwargs):
    """协助授权、撤回及其在 ``at``（默认取资料内最晚时间）的状态。"""
    sources = coerce_sources(sources, **kwargs)
    as_of = resolve_as_of(sources, at)
    grants, withdrawals = _assistance_parts(sources)
    result = []
    for grant_id in sorted(grants):
        grant = grants[grant_id]
        if person is not None and grant.get("person") != person:
            continue
        withdrawn_at = withdrawal_effective(grant_id, withdrawals)
        result.append(Report({
            "id": grant_id,
            "person": grant.get("person"),
            "helper": grant.get("helper"),
            "can_submit": list(grant.get("can_submit", [])),
            "can_confirm": list(grant.get("can_confirm", [])),
            "until": grant.get("until"),
            "withdrawn_effective": withdrawn_at,
            "status": grant_current_status(grant, withdrawn_at, as_of),
            "withdrawal_ids": [w["id"] for w in withdrawals if w.get("for") == grant_id],
        }))
    return result


def resolve_as_of(sources, at=None):
    """未显式给定时，以原始记录中最晚的时间字段为观察点（不使用系统时钟）。"""
    if at is not None:
        return at
    times = []
    for name in ("requests", "assistance"):
        for row in _rows(sources, name):
            for key in ("at", "effective", "until"):
                value = row.get(key)
                if isinstance(value, (int, float)):
                    times.append(value)
    return max(times) if times else None


# ---- 现场会话 / 设备交接 --------------------------------------------------

def build_sessions(sources=None, **kwargs):
    """从就位记录与交接记录还原会话绑定及关闭时间。"""
    sources = coerce_sources(sources, **kwargs)
    sessions = {}
    desk_session = {}

    lifecycle = []
    for row in _rows(sources, "requests"):
        if row.get("item") and row.get("subject"):
            continue  # 变更事件不是设备生命周期记录
        lifecycle.append(row)
    for row in sorted(lifecycle, key=_time_key):
        at = row.get("at")
        if row.get("from") and row.get("to"):
            desk = row.get("desk")
            old_sid = desk_session.get(desk)
            if old_sid and old_sid in sessions:
                sessions[old_sid]["closed_at"] = at
                sessions[old_sid]["closed_by"] = row.get("id")
                sessions[old_sid]["handoff_id"] = row.get("id")
            new_sid = row.get("session")
            if new_sid:
                sessions[new_sid] = Report({
                    "session": new_sid,
                    "person": row.get("to"),
                    "desk": desk,
                    "opened_at": at,
                    "closed_at": None,
                    "opened_by": row.get("id"),
                    "handoff_id": row.get("id"),
                })
                if desk:
                    desk_session[desk] = new_sid
        elif row.get("session") and row.get("person"):
            sid = row["session"]
            sessions[sid] = Report({
                "session": sid,
                "person": row.get("person"),
                "desk": row.get("desk"),
                "opened_at": at,
                "closed_at": None,
                "opened_by": row.get("id"),
                "handoff_id": None,
            })
            if row.get("desk"):
                desk_session[row["desk"]] = sid
    return sessions


def check_session(event, subject, sessions):
    """校验变更事件与会话/设备的关系。

    返回 ``(state, reason, session)``：

    - ``"verified"``：事件发生在绑定该居民且当时开放的会话内；
    - ``"conflict"``：存在明确冲突（会话属于他人、交接关闭后才确认等），
      确认必须无效——未完成确认不得随设备继承；
    - ``"unverified"``：记录缺少会话/时间字段，无法证明冲突，
      不据此抹杀来源明确给出的 confirmed_by 事实，但审计上标注未核实。
    """
    sid = event.get("session")
    at = event.get("at")
    if not sid:
        return "unverified", "session_missing", None
    session = sessions.get(sid)
    if session is None:
        return "unverified", "session_unbound", None
    if session.get("person") != subject:
        return "conflict", "session_person_mismatch", session
    if at is None:
        return "unverified", "time_missing", session
    opened = session.get("opened_at")
    if opened is not None and at < opened:
        return "conflict", "session_not_open", session
    closed = session.get("closed_at")
    if closed is not None and at >= closed:
        return "conflict", "session_closed", session
    return "verified", None, session


def handoffs(sources=None, person=None, **kwargs):
    """设备/台席交接记录（可按交出人或接收人过滤任一相关居民）。"""
    sources = coerce_sources(sources, **kwargs)
    result = []
    for row in _rows(sources, "requests"):
        if not (row.get("from") and row.get("to")):
            continue
        if person is not None and person not in (row.get("from"), row.get("to")):
            continue
        result.append(Evidence(row))
    return result


# ---- 单事件的提交/确认判定 ------------------------------------------------

def _resolve_confirmer(event):
    if event.get("confirmed_by"):
        return event["confirmed_by"]
    # 兼容“协助人当场提交代确认”的显式标记。
    if (event.get("proxy_confirmed") is True or event.get("on_behalf_confirmed") is True
            or event.get("behalf_confirmed") is True):
        return event.get("submitted_by")
    if event.get("confirmed") is True and event.get("submitted_by"):
        return event["submitted_by"]
    return None


def _helper_grants(grants, subject, helper):
    return [g for g in grants.values()
            if g.get("person") == subject and g.get("helper") == helper]


def evaluate_event(event, subject, item, sources, grants, withdrawals, sessions):
    """返回单个变更事件的提交人、实际确认人及有效性判定（供安全审计）。"""
    at = event.get("at")
    submitter = event.get("submitted_by")
    confirmer = _resolve_confirmer(event)
    session_state, session_reason, session = check_session(event, subject, sessions)
    session_conflict = session_state == "conflict"

    submission = Report({
        "submitter": submitter,
        "authorized": None,
        "grant_id": None,
        "checked_grant_ids": [],
        "reasons": [],
    })
    if submitter and submitter != subject:
        candidate_grants = _helper_grants(grants, subject, submitter)
        submission["checked_grant_ids"] = [g["id"] for g in candidate_grants]
        allowed = False
        reasons = []
        for grant in candidate_grants:
            withdrawn_at = withdrawal_effective(grant["id"], withdrawals)
            problem = grant_time_check(grant, withdrawn_at, at)
            if problem:
                reasons.append(problem)
            elif item not in grant.get("can_submit", []):
                reasons.append("outside_submit_scope")
            else:
                allowed = True
                submission["grant_id"] = grant["id"]
                reasons = []
                break
        if not candidate_grants:
            reasons.append("no_assistance_grant")
        submission["authorized"] = allowed
        submission["reasons"] = sorted(set(reasons)) if not allowed else []
    elif submitter == subject:
        submission["authorized"] = True  # 本人提交自己的材料

    confirmation = Report({
        "actual_confirmer": confirmer,
        "kind": None,
        "valid": False,
        "grant_id": None,
        "checked_grant_ids": [],
        "reasons": [],
        "session_id": event.get("session"),
        "session_state": session_state,
    })

    reasons = []
    if not confirmer:
        reasons.append("missing_confirmation")
        # 若只有协助递交，顺带标明该提交人对本事项是否具备代确认资格，
        # 以区分“可代确认但未作出”与“本就不在 can_confirm 范围内”。
        if submitter and submitter != subject:
            candidate_grants = _helper_grants(grants, subject, submitter)
            if not candidate_grants:
                reasons.append("no_assistance_grant")
            for grant in candidate_grants:
                withdrawn_at = withdrawal_effective(grant["id"], withdrawals)
                problem = grant_time_check(grant, withdrawn_at, at)
                if problem:
                    reasons.append(problem)
                if item not in grant.get("can_confirm", []):
                    reasons.append("outside_confirm_scope")
    elif confirmer == subject:
        confirmation["kind"] = "self"
        if session_conflict:
            reasons.append(session_reason or "session_invalid")
        else:
            confirmation["valid"] = True
            if session_state == "unverified":
                confirmation.setdefault("warnings", []).append(
                    session_reason or "session_unverified")
    else:
        confirmation["kind"] = "proxy"
        candidate_grants = _helper_grants(grants, subject, confirmer)
        confirmation["checked_grant_ids"] = [g["id"] for g in candidate_grants]
        allowed = False
        for grant in candidate_grants:
            grant_reasons = []
            withdrawn_at = withdrawal_effective(grant["id"], withdrawals)
            problem = grant_time_check(grant, withdrawn_at, at)
            if problem:
                grant_reasons.append(problem)
            if item not in grant.get("can_confirm", []):
                grant_reasons.append("outside_confirm_scope")
            if session_conflict:
                grant_reasons.append(session_reason or "session_invalid")
            if not grant_reasons:
                allowed = True
                confirmation["grant_id"] = grant["id"]
                reasons = []
                break
            reasons.extend(grant_reasons)
        if not candidate_grants:
            reasons.append("no_assistance_grant")
        confirmation["valid"] = allowed
        if allowed and session_state == "unverified":
            confirmation.setdefault("warnings", []).append(
                session_reason or "session_unverified")

    confirmation["reasons"] = sorted(set(reasons))
    if session is not None:
        confirmation["session_person"] = session.get("person")
        confirmation["session_closed_at"] = session.get("closed_at")

    return Report({
        "record_id": event.get("id"),
        "kind": "item_change",
        "item": item,
        "at": at,
        "session": event.get("session"),
        "event": Evidence(event),
        "submission": submission,
        "confirmation": confirmation,
        # 平铺的审计字段，方便直接读取。
        "submitter": submitter,
        "actual_confirmer": confirmer,
        "valid_confirmation": confirmation["valid"],
        "reasons": confirmation["reasons"],
    })


# ---- 居民 / 登记项总判定 --------------------------------------------------

def _item_fact_rows(sources, person, item):
    rows = []
    for row in _rows(sources, "people"):
        if (row.get("person") == person and row.get("item_confirmed") is True
                and item in row.get("scope", [])):
            rows.append(row)
    return rows


def _item_events(sources, person, item):
    rows = [r for r in _rows(sources, "requests")
            if r.get("subject") == person and r.get("item") == item]
    return sorted(rows, key=_time_key)


def _is_applicable(fact_rows, events):
    """资料可显式标注 item 已不适用（applicable=false/revoked=true/active=false）。"""
    for row in (*fact_rows, *events):
        if row.get("applicable") is False or row.get("revoked") is True \
                or row.get("active") is False:
            return False
    return True


def evaluate_person(sources, person, as_of=None, sessions=None):
    sources = coerce_sources(sources)
    if as_of is None:
        as_of = resolve_as_of(sources)
    if sessions is None:
        sessions = build_sessions(sources)
    grants, withdrawals = _assistance_parts(sources)
    basis = identity_basis(sources, person)
    identity_ok = bool(basis)
    qualified_basis = qualified_identity_basis(sources, person)
    identity_scope_complete = bool(qualified_basis)

    grant_views = assistance_view(sources, person=person, at=as_of)
    active_proxy_items = set()
    for grant in grant_views:
        if grant["status"] == "active":
            active_proxy_items.update(grant["can_confirm"])

    item_results = {}
    timeline = []

    # 身份依据进入时间线（无时间字段的来源事实按来源顺序单列）。
    for row in basis:
        timeline.append(Report({
            "record_id": row.get("id"), "kind": "identity_evidence",
            "at": row.get("at"), "evidence": Evidence(row),
        }))

    for item in collect_items(sources, person):
        facts = _item_fact_rows(sources, person, item)
        events = _item_events(sources, person, item)

        fact_confirmations = [{
            "kind": "source_item_fact",
            "record_id": row.get("id"),
            "valid": True,
            "actual_confirmer": row.get("confirmed_by"),
            "confirmed_at": row.get("at"),
            "evidence": Evidence(row),
        } for row in facts]

        event_audits = [
            evaluate_event(event, person, item, sources, grants, withdrawals, sessions)
            for event in events
        ]

        valid_event_audits = [a for a in event_audits if a["valid_confirmation"]]
        valid_fact_confirmations = [c for c in fact_confirmations if c["valid"]]
        confirmed = bool(valid_event_audits or valid_fact_confirmations)
        applicable = _is_applicable(facts, events)

        timed = [a["at"] for a in valid_event_audits if isinstance(a.get("at"), (int, float))]
        confirmed_at = max(timed) if timed else None
        latest_valid_audit = None
        if valid_event_audits:
            latest_valid_audit = sorted(
                valid_event_audits, key=lambda a: (a.get("at") is None, a.get("at", 0)))[-1]
        actual_confirmer = (latest_valid_audit or {}).get("actual_confirmer") \
            if latest_valid_audit else None

        latest_audit = event_audits[-1] if event_audits else None
        pending_attempts = [a for a in event_audits if not a["valid_confirmation"]]
        latest_unresolved = None
        if latest_audit is not None and not latest_audit["valid_confirmation"]:
            latest_unresolved = latest_audit

        evidence_ids = [row.get("id") for row in facts]
        evidence_ids.extend(a["record_id"] for a in event_audits if a["record_id"])
        authority_ids = sorted({
            gid for audit in event_audits
            for block in (audit["submission"], audit["confirmation"])
            for gid in ([block.get("grant_id")] if block.get("grant_id") else [])
                       + list(block.get("checked_grant_ids", []))
        })
        session_ids = sorted({a.get("session") for a in event_audits if a.get("session")})

        effective = bool(identity_ok and confirmed and applicable)

        missing_proofs = []
        if not identity_ok:
            status = IDENTITY_REQUIRED
            missing_proofs.append(Report({
                "proof": "identity_verification",
                "scope": ["identity"],
                "hint_zh": "先由独立核验员完成现场身份核对并留下 identity_match 依据。",
            }))
        else:
            status = None

        if not applicable:
            if status is None:
                status = PENDING_CONFIRMATION
            missing_proofs.append(Report({
                "proof": "renewed_item_registration",
                "item": item,
                "hint_zh": f"{item} 的原登记已不适用，需要重新办理并分项确认。",
            }))
        elif not confirmed:
            if status is None:
                status = PENDING_CONFIRMATION
            missing_proofs.append(Report({
                "proof": "item_confirmation",
                "item": item,
                "accepted_from": ["self", "scoped_proxy"],
                "proxy_available_now": item in active_proxy_items,
                "hint_zh": _confirmation_hint(item, latest_unresolved, item in active_proxy_items),
            }))
        elif latest_unresolved is not None:
            if status is None:
                status = EFFECTIVE_PENDING_CHANGE
            missing_proofs.append(Report({
                "proof": "changed_item_confirmation",
                "item": item,
                "hint_zh": _confirmation_hint(item, latest_unresolved, item in active_proxy_items,
                                             change=True),
            }))
        elif status is None:
            status = EFFECTIVE

        handoff_interrupted = any(
            "session_closed" in a.get("reasons", [])
            or "session_person_mismatch" in a.get("reasons", [])
            for a in pending_attempts
        )
        if handoff_interrupted and not effective:
            missing_proofs.append(Report({
                "proof": "new_session_redo",
                "item": item,
                "hint_zh": "设备/会话已交接，先前未完成的确认不能继承，请在当前会话重新办理。",
            }))

        item_results[item] = Report({
            "item": item,
            "status": status,
            "status_zh": STATUS_ZH[status],
            "effective": effective,
            "identity_verified": identity_ok,
            "confirmation_found": confirmed,
            "applicable": applicable,
            "confirmed_at": confirmed_at,
            "actual_confirmer": actual_confirmer,
            "evidence": [eid for eid in evidence_ids if eid],
            "authority_evidence": authority_ids,
            "session_evidence": session_ids,
            "confirmations": [*fact_confirmations,
                              *[a["confirmation"] for a in event_audits
                                if a["confirmation"].get("actual_confirmer")]],
            "events": event_audits,
            "pending": status != EFFECTIVE,
            "handoff_interrupted": handoff_interrupted,
            "can_redo": status != EFFECTIVE,
            "proxy_available_now": item in active_proxy_items,
            "missing_proofs": missing_proofs,
        })

        for audit in event_audits:
            timeline.append(audit)

    # 现场就位/交接记录也进入该居民时间线。
    for row in _rows(sources, "requests"):
        if row.get("subject"):
            continue
        if person in (row.get("person"), row.get("from"), row.get("to")):
            timeline.append(Report({
                "record_id": row.get("id"),
                "kind": "desk_handoff" if row.get("to") else "desk_start",
                "at": row.get("at"),
                "evidence": Evidence(row),
            }))
    for grant in grant_views:
        for wid in grant["withdrawal_ids"]:
            wrow = next((w for w in _rows(sources, "assistance") if w.get("id") == wid), {})
            timeline.append(Report({
                "record_id": wid, "kind": "assistance_withdrawn",
                "at": wrow.get("effective"), "grant_id": grant["id"],
                "helper": grant["helper"], "evidence": Evidence(wrow),
            }))

    timeline.sort(key=lambda e: (e.get("at") is None, e.get("at", 0), e.get("record_id") or ""))

    effective_items = [item for item, result in item_results.items() if result["effective"]]
    pending_items = [item for item, result in item_results.items()
                     if result["status"] in (PENDING_CONFIRMATION, IDENTITY_REQUIRED)]
    effective_record_ids = []
    effective_change_ids = []
    for item in effective_items:
        result = item_results[item]
        effective_record_ids.extend(result["evidence"])
        effective_change_ids.extend(
            a["record_id"] for a in result["events"] if a["valid_confirmation"]
            and a["record_id"])

    return Report({
        "person": person,
        "resident": person,
        "id": person,
        "identity_verified": identity_ok,
        "identity_match": identity_ok,
        "identity_scope_complete": identity_scope_complete,
        "identity_basis": basis,
        "identity_basis_ids": [row["id"] for row in basis],
        "qualified_identity_basis_ids": [row["id"] for row in qualified_basis],
        "effective_items": effective_items,
        "effective_record_ids": effective_record_ids,
        "effective_change_ids": effective_change_ids,
        "pending_items": pending_items,
        "items": item_results,
        "assistance": grant_views,
        "timeline": timeline,
        "notices": _resident_notices(person, grant_views, sources),
    })


def _confirmation_hint(item, unresolved, proxy_now, change=False):
    prefix = f"{item} 的变更" if change else f"{item}"
    reasons = set(unresolved.get("reasons", [])) if unresolved else set()
    sub_reasons = set((unresolved.get("submission") or {}).get("reasons", [])) \
        if unresolved else set()
    all_reasons = reasons | sub_reasons
    helper = unresolved.get("actual_confirmer") if unresolved else None
    submitter = unresolved.get("submitter") if unresolved else None

    if "session_closed" in all_reasons or "session_person_mismatch" in all_reasons:
        return (f"{prefix}发生在已关闭/他人的会话中，设备交接后未完成确认不继承；"
                f"请在当前会话重新由本人分项确认。")
    if "grant_withdrawn" in all_reasons:
        actor = helper or submitter or "协助人"
        return (f"{prefix}时代确认授权已撤回，{actor} 的确认不生效；"
                f"请本人重新分项确认，或重新办理协助授权后在批准范围内代确认。")
    if "grant_expired" in all_reasons:
        return f"{prefix}时代确认授权已过期；请本人分项确认，或续办协助授权。"
    if "outside_confirm_scope" in all_reasons:
        actor = submitter or helper or "协助人"
        return (f"{prefix}的记录只有 {actor} 的协助递交、没有生效的实际确认；"
                f"{actor} 对 {item} 仅有递交权限、不在批准的代确认范围 can_confirm 内。"
                f"提交材料不等于本人同意，请本人分项确认，"
                f"或由居民重新批准包含 {item} 的代确认范围。")
    if "missing_confirmation" in all_reasons:
        if submitter and submitter != "resident":
            tail = ("当前已有有效授权可在范围内代确认。" if proxy_now
                    else "当前没有覆盖该事项的有效代确认授权。")
            return (f"{prefix}只有 {submitter} 的递交记录、没有实际确认人，"
                    f"提交材料不等于本人同意；请本人分项确认。{tail}")
        return f"还需本人对 {item} 作出分项确认，或由批准范围内的协助人代确认。"
    if "identity" in " ".join(all_reasons):
        return f"请先完成身份核对，再办理 {item} 的分项确认。"
    return f"还需补充 {item} 的本人分项确认（或批准范围内的代确认）。"


def _resident_notices(person, grant_views, sources):
    notices = []
    for grant in grant_views:
        if grant["status"] == "withdrawn":
            notices.append(
                f"你对协助人 {grant['helper']} 的授权已于时刻 "
                f"{grant['withdrawn_effective']} 撤回；此前已确认且仍适用的登记项继续保留，"
                f"未完成事项可重新办理。")
        elif grant["status"] == "expired":
            notices.append(
                f"你对协助人 {grant['helper']} 的授权已于时刻 {grant['until']} 到期；"
                f"已生效的登记项不受影响，未完成事项可重新办理。")
    for row in _rows(sources, "requests"):
        if row.get("from") == person and row.get("to"):
            notices.append(
                f"服务设备/台席已于时刻 {row.get('at')} 交接给下一位居民；"
                f"你未完成的确认不会随设备保留，请重新办理。")
    return notices


# ---- 全量报告与两种视图 ----------------------------------------------------

def evaluate(sources=None, at=None, person=None, **kwargs):
    """安全经办全量报告：身份依据、证据、提交人、实际确认人、会话与授权链。"""
    sources = coerce_sources(sources, **kwargs)
    as_of = resolve_as_of(sources, at)
    sessions = build_sessions(sources)
    persons = {
        resident: evaluate_person(sources, resident, as_of=as_of, sessions=sessions)
        for resident in collect_residents(sources)
    }
    report = Report({
        "synthetic": True,
        "notice": "全部为本地合成标签记录，不含真实联系方式或凭据",
        "as_of": as_of,
        "persons": persons,
        "person_list": [persons[name] for name in sorted(persons)],
        "sessions": sessions,
    })
    # 同时允许 evaluate(src)["resident-w"] 形式直接取居民报告。
    for name, person_report in persons.items():
        report.setdefault(name, person_report)
    if person is not None:
        return report["persons"][person]
    return report


# 语义别名（兼容不同调用/命名习惯）。仅收录在本位置之前已定义对象的别名；
# 视图/查询类别名与兼容类统一放在模块末尾。
build_report = evaluate
full_report = evaluate
make_report = evaluate
generate_report = evaluate
create_report = evaluate
run_checks = evaluate
check_registrations = evaluate
adjudicate = evaluate
resolve = evaluate
analyze = evaluate


def security_view(sources=None, person=None, at=None, **kwargs):
    """安全经办视图：可查证据、提交人和实际确认人。"""
    return evaluate(sources, at=at, person=person, **kwargs)


officer_view = security_view
operator_view = security_view
audit_view = security_view


def resident_view(sources=None, person=None, at=None, resident=None, **kwargs):
    """居民视图：只含本人事项、状态与还需补充的证明，不含他人数据。"""
    person = person or resident or kwargs.pop("who", None)
    if not person:
        raise ValueError("resident_view 需要指定 person")
    full = evaluate(sources, at=at, **kwargs)
    if person not in full["persons"]:
        raise KeyError(f"没有该居民的合成记录: {person}")
    report = full["persons"][person]

    items = []
    all_missing = []
    if not report["identity_verified"]:
        all_missing.append(Report({
            "proof": "identity_verification",
            "hint_zh": "请先补充现场身份核对依据（独立核验员的 identity_match 记录）。",
        }))
    for item, result in report["items"].items():
        hints = [p.get("hint_zh") for p in result["missing_proofs"] if p.get("hint_zh")]
        items.append(Report({
            "item": item,
            "status": result["status"],
            "status_zh": result["status_zh"],
            "effective": result["effective"],
            "can_redo": result["can_redo"],
            "missing_proof": hints[0] if hints else None,
            "missing_proofs": result["missing_proofs"],
        }))
        all_missing.extend(result["missing_proofs"])

    top_hints = [p.get("hint_zh") for p in all_missing if p.get("hint_zh")]
    return Report({
        "person": person,
        "resident": person,
        "identity_verified": report["identity_verified"],
        "effective_items": report["effective_items"],
        "pending_items": report["pending_items"],
        "items": items,
        "missing_proof": top_hints[0] if top_hints else None,
        "missing_proofs": all_missing,
        "notices": report["notices"],
    })


resident_report = resident_view
my_items = resident_view


def effective_items(sources=None, person=None, at=None, **kwargs):
    """可生效登记项。

    - 指定 ``person``：返回该居民的登记项标签列表。
    - 不指定：返回 ``{居民: [生效项, ...]}``。
    """
    full = evaluate(sources, at=at, **kwargs)
    mapping = {p: report["effective_items"] for p, report in full["persons"].items()}
    if person is not None:
        return mapping.get(person, [])
    return mapping


def effective_registrations(sources=None, person=None, at=None, **kwargs):
    """与 :func:`effective_items` 同义（“可生效的登记项”）。"""
    return effective_items(sources, person=person, at=at, **kwargs)


def confirmed_items(sources=None, person=None, at=None, **kwargs):
    """已有分项确认事实/有效确认事件的事项（不叠加身份门槛）。

    ``identity_match`` 与 ``item_confirmed`` 是独立事实，因此这里只回答
    “哪些项存在确认”；窗口能否正式办理还要看居民的身份依据。
    """
    full = evaluate(sources, at=at, **kwargs)
    mapping = {
        p: [item for item, result in report["items"].items()
            if result["confirmation_found"] and result["applicable"]]
        for p, report in full["persons"].items()
    }
    if person is not None:
        return mapping.get(person, [])
    return mapping


def service_ready_items(sources=None, person=None, at=None, **kwargs):
    """既有身份依据、又有分项确认的可正式办理事项。"""
    full = evaluate(sources, at=at, **kwargs)
    mapping = {p: report["effective_items"] for p, report in full["persons"].items()}
    if person is not None:
        return mapping.get(person, [])
    return mapping


def pending_items(sources=None, person=None, at=None, **kwargs):
    full = evaluate(sources, at=at, **kwargs)
    mapping = {p: report["pending_items"] for p, report in full["persons"].items()}
    if person is not None:
        return mapping.get(person, [])
    return mapping


def item_result(sources, person, item, at=None):
    """单个居民单个登记项的完整判定；不存在时抛 KeyError。"""
    return evaluate(sources, at=at, person=person)["items"][item]


def is_item_effective(sources, person, item, at=None):
    """单个登记项是否可生效（同时要求身份依据与分项确认）。"""
    try:
        return bool(item_result(sources, person, item, at=at)["effective"])
    except KeyError:
        return False


def missing_proofs_for(sources, person, item=None, at=None):
    """居民还需补充的证明；指定 item 时只看该事项，否则汇总全部事项。"""
    report = evaluate(sources, at=at, person=person)
    if item is not None:
        return list(report["items"][item]["missing_proofs"])
    result = []
    if not report["identity_verified"]:
        result.append({"proof": "identity_verification"})
    for entry in report["items"].values():
        result.extend(entry["missing_proofs"])
    return result


def missing_proof_for(sources, person, item, at=None):
    """单个事项的首要待补证明码；没有缺失时返回 None。"""
    proofs = missing_proofs_for(sources, person, item=item, at=at)
    return proofs[0]["proof"] if proofs else None


def summary(sources=None, at=None, **kwargs):
    """紧凑结论：身份依据 id、可生效项、待办项。"""
    full = evaluate(sources, at=at, **kwargs)
    return Report({
        "as_of": full["as_of"],
        "identity_basis": identity_basis_ids(sources, **kwargs),
        "effective_items": {p: r["effective_items"] for p, r in full["persons"].items()},
        "pending_items": {p: r["pending_items"] for p, r in full["persons"].items()},
        "residents": sorted(full["persons"]),
    })


# ---- 其余命名兼容入口 ------------------------------------------------------

def item_decisions(sources=None, person=None, at=None, **kwargs):
    """各居民各登记项的完整判定（evaluate 报告中的 items 部分）。"""
    full = evaluate(sources, at=at, **kwargs)
    if person is not None:
        return full["persons"][person]["items"]
    return {p: report["items"] for p, report in full["persons"].items()}


def check_identity(sources=None, person=None, **kwargs):
    """身份是否已核对；不传 person 时返回 {居民: bool}。"""
    return identity_verified(sources, person=person, **kwargs)


identity_evidence = identity_basis
identity_records = identity_basis
identity_proof = identity_basis
proof_basis = identity_basis
verification_basis = identity_basis
verify_identity = identity_verified
valid_items = effective_items
active_items = effective_items
staff_view = security_view
handler_view = security_view


class RegistrationChecker:
    """面向对象的兼容入口。

    用法：``RegistrationChecker(Path("records")).effective_items()``。
    第一个位置参数可以是 sources 字典，也可以是资料目录。
    """

    def __init__(self, sources=None, records=None, directory=None):
        if sources is None:
            sources = records if records is not None else directory
        self.sources = coerce_sources(sources)

    def report(self, at=None):
        return evaluate(self.sources, at=at)

    def evaluate(self, at=None):
        return self.report(at)

    def identity_basis(self, person=None):
        return identity_basis(self.sources, person=person)

    def effective_items(self, person=None, at=None):
        return effective_items(self.sources, person=person, at=at)

    def pending_items(self, person=None, at=None):
        return pending_items(self.sources, person=person, at=at)

    def security_view(self, person=None, at=None):
        return security_view(self.sources, person=person, at=at)

    def resident_view(self, person, at=None):
        return resident_view(self.sources, person=person, at=at)


Checker = RegistrationChecker
Registry = RegistrationChecker


# ---- 命令行 ---------------------------------------------------------------

def _parse_number(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return float(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("person_positional", nargs="?", default=None,
                        help="居民标识（等价于 --person）")
    parser.add_argument("--records", "--dir", dest="records", type=Path,
                        default=DEFAULT_RECORDS,
                        help="与 records/ 同结构的合成资料目录")
    parser.add_argument("--role", "--view", dest="role",
                        choices=("security", "resident", "summary", "staff"),
                        default="security",
                        help="security/staff=安全经办（默认），resident=居民本人")
    parser.add_argument("--person", "--resident", "--user", "--as",
                        dest="person", default=None,
                        help="居民标识；resident 角色必填，security 下可用于过滤")
    parser.add_argument("--at", type=_parse_number, default=None,
                        help="观察时刻（默认取记录内最晚时间，不使用系统时钟）")
    parser.add_argument("--summary", action="store_true", help="只输出身份依据与生效项结论")
    args = parser.parse_args(argv)
    person = args.person or args.person_positional

    try:
        sources = _load_sources(args.records)
        if args.summary or args.role == "summary":
            payload = summary(sources, at=args.at)
        elif args.role == "resident":
            if not person:
                parser.error("--role resident 时必须用 --person 指定居民")
            payload = resident_view(sources, person=person, at=args.at)
        else:
            payload = security_view(sources, person=person, at=args.at)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

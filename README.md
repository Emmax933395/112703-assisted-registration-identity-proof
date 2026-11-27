# 代办登记的当事人身份核验与分项确认

联络方式仅用标签。`identity_match` 和 `item_confirmed` 是来源各自提供的独立事实。资料均为本地合成记录，不包含、也不采集真实联系方式或凭据。

以 Python 3.11.2 运行，无第三方依赖。`records/` 中的 `people`、`assistance`、`requests` 对应独立来源。每份材料是 JSON 对象数组，`id` 在同一来源内唯一。报告和观察的时间以各原始记录给出的字段为准（不读取系统时钟）。

```sh
python3 -m unittest -v          # 读取测试 + 判定规则测试
python3 records_view.py         # 资料入口：来源、记录标识、条数
python3 registration.py --summary
```

## 本组合成资料的核对结论

```sh
python3 registration.py --summary
```

- **身份核对依据**
  - `resident-w`：`id-w`（`proof=front_desk`，`identity_match=true`，`scope=["identity"]`）。该依据只证明“核对的是谁”，不能当作 `contact-A/B` 的分项确认。
  - `resident-z`：`id-z`（`proof=front_desk`，`identity_match=true`）；未注明登记项范围，因此不支持任何事项结论。
- **可生效的登记项**
  - `resident-w` → 仅 `contact-A`：有独立分项事实 `item-w`（`item_confirmed=true`，范围 `contact-A`），且 `change-a` 为本人在 `visit-w` 会话（时刻 40）确认；实际确认人 `resident-w`。
  - `contact-B` **不生效**：`change-b`（时刻 42）只有协助人 `vol-a` 的 `submitted_by` 递交记录，没有 `confirmed_by`。`as-1` 允许其递交 B（`can_submit` 含 B），但代确认范围 `can_confirm` 只有 A；递交材料不等于本人同意。
  - `resident-z` → 暂无登记项。
- **撤回与设备交接**
  - `withdraw-1` 自时刻 43 撤回 `as-1`：时刻 42 的 B 递交仍属授权录入，但此后协助人不能再代确认；撤回不影响此前本人/合规代确认已生效的事项。
  - `swap-desk`（时刻 45，D4：w → z，新会话 `visit-z`）关闭 `visit-w`。B 作为未完成确认留在 `resident-w` 名下、可重新办理，既不自动生效，也不随设备/新会话由 `resident-z` 继承。

## 判定规则（`registration.py`）

1. **按范围使用证据**：身份证据只支撑身份结论；只有 `item_confirmed=true` 且事项列入该记录 `scope` 时，才构成对应事项的分项确认。
2. **提交 ≠ 确认**：`submitted_by` 只形成递交/录入审计；事项生效必须有本人 `confirmed_by == subject`，或授权协助人在 `can_confirm` 范围内、授权时间窗内（`at < withdrawal.effective` 且 `at <= until`）的代确认。`can_submit` 范围更宽也不产生确认效力。
3. **会话/设备不继承**：台席就位记录建立会话绑定，交接记录关闭旧会话。旧会话关闭后的确认、或拿他人会话提交的本人事项，判定为 `session_closed` / `session_person_mismatch` 而无效；缺少会话字段时标记为 `unverified`，但不抹杀记录中明确的 `confirmed_by` 事实。
4. **分项保留与重新办理**：各事项独立判定。撤回协助或单项换号只影响相关授权/事项；其他已确认且仍适用的事项继续生效。已有确认但出现未确认的新变更时，状态为 `effective_pending_change`（旧确认保留、新变更待确认）；未生效事项给出 `missing_proofs` 与重新办理选项。资料可用 `"applicable": false`（或 `revoked: true`）标注原登记已不适用。
5. **身份依据与分项确认并列**：报告分别给出 `identity_basis` 与 `confirmation_found`；窗口正式办理口径 `effective` / `effective_items` 同时要求身份依据与分项确认，`confirmed_items()` 则只回答独立的分项确认事实。

## 两种查看角色

安全经办视图（默认；可查证据 id、提交人、实际确认人、授权/撤回、会话与逐条判定理由）：

```sh
python3 registration.py                       # 全量
python3 registration.py --person resident-w   # 单个居民的完整审计链
python3 records_view.py --report              # 同一入口的等价命令
```

居民视图（只含本人事项、状态和还需补哪种证明，不含他人记录或审计字段）：

```sh
python3 registration.py --role resident --person resident-w
python3 registration.py --role resident --person resident-z
```

`--at N` 可按资料内的抽象时间重放某一观察点（例如撤回生效前后）；默认取全部记录中的最晚时间。`--records DIR` 可指定同结构的其他合成资料目录。

## 编程接口

```python
from records_view import load_sources
from registration import (
    evaluate, identity_basis, effective_items,
    security_view, resident_view, summary,
)

sources = load_sources("records")
identity_basis(sources)                 # {居民: [身份证据记录, ...]}，记录可直接与 id 比较
effective_items(sources, "resident-w")  # ["contact-A"]
evaluate(sources)                       # 安全经办全量报告
resident_view(sources, "resident-w")    # 居民最小视图
```

公共函数也接受资料目录路径（`evaluate("records")`）。`registration_view`、`decisions`、`verify`、`report`、`service` 等模块名是指向 `registration` 的薄兼容入口。规则的可执行说明见 `test_registration.py`，其中用临时合成资料模拟了范围内代确认、越权代确认、撤回/到期时点、交接后补确认被拒、跨会话不继承、撤回/换号后其他事项保留等情形。

资料读取入口仍按 `--source` / `--offset` / `--limit` 分页，`--records` 可指定同样结构的其他资料目录。

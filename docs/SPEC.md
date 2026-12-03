# 小区共享车位续租入口实验接口约定

## 查询

请求使用 JSON 对象。`request_id` 在同一读者下唯一，完全相同的重试读取已签发回执。`subject` 关联同一次业务，`text` 是原始查询。`district`、`category` 可限制地区与产权分区，`shift_hours` 描述请求规格。`amount` 与 `limit` 为正整数。`from_request` 关联本读者同一业务的前序回执。

`at` 是 UTC Unix 秒，可省略。目录、词典和观测取当时版本。历史请求仍需通过现在的授权和禁令。目录条目、关闭令和有效期均使用 `[opens, closes)`。

## 目录与限制

一个目录条目由 `identifier`、`title`、`detail`、`source`、`district`、`category`、`tags`、`audience`、`opens`、`closes`、`capacity`、`shift_hours`、`quality`、`fallback`、`flags` 和 `partner` 给出。`sequence` 为来源端单调游标，`upsert` 替换条目，`withdraw` 保留游标并移出当前目录。`fallback` 的单位为 h，在没有可用观测时使用。剔除暂停续租的车位和可共享时间不足的入口。

`POST /api/admin/stage` 使用 `draft, expected_generation, changes` 准备增量，`publish` 使用 `draft, effective_at` 签发，`restore` 使用 `target_generation, expected_generation, effective_at` 恢复旧内容并保留当前游标。相同编号和版本的相同操作可重试，提交到旧世代会得到 409。`restrictions` 用 `rules` 全量替换现行限制，包含 `kind, selector, subject, opens, closes, reason`。授权的 `subject` 为 `principal:role`，角色须出现在条目 `audience`。

## 检索与在线特征

主通道采用稀有词覆盖，只统计可见且通过准入的目录。第二候选来源为 `phrase_chain`。系统以 `weight / (rrf_floor + rank)` 合并两个通道，原始分数不跨通道直接比较。名次和平分按标识稳定打破。

`observations` 用 `rows` 追加 `review_hours`，包含 `identifier, field, sampled, received, schema, unit, value, origin`。`lexicon` 用 `entries` 提交 `source, target, priority, scope`。两者均带 `expected_generation` 与 `effective_at`。第 2 版使用 h，第 1 版的 min 按 `legacy_factor` 转换。采样与交付两时刻都不晚于查询时才可用，并受 `feature_ttl` 约束。按采样时间及来源稳定选择最近快照。

## 签发与反馈

`renewal_entry` 是最终列表，`selection` 是给社区共享停车运营的业务摘要。`rejected` 给出过滤原因汇总，未授权条目不参与候选统计。`binding` 记录目录、词典、限制和观测版本。上游换版后旧回执返回 `edition_changed`，客户端以新请求编号重新查询。反馈字段为 `request_id, action_id, kind, item_id, note`，同一 `action_id` 可安全重试。
本服务支持 `experiment`，签发实验配置并按同一流量层去重。

## 续问与改口（车区更正）

续问通过 `from_request` 关联同读者、同 `subject` 的前序回执，并把前序的车区（`district`）、产权分区（`category`）和停车时段（`shift_hours`）作为继承条件；回执的 `conversation` 块给出本笔实际生效的条件及其来源（`current` 本笔显式、`prior_turn` 继承、`amendment` 改口覆盖）。

`POST /api/renew/amend` 提交一次车区改口，字段为 `amend_id, subject, origin_request, district, expected_revision`，可选 `at`（UTC 秒，默认当前时刻）。改口以 `(principal, subject)` 维护单调 `revision`，`expected_revision` 必须等于当前头版本，否则返回 `stale_conversation_revision`（409）。同一 `amend_id` 的重试是幂等的：完全相同只生效一次并回 `duplicate: true`，载荷变化返回 `action_conflict`；把车区改成当前已生效车区返回 `amendment_without_change`。

改口一旦生效，后续续问在没有显式车区时按改口后的车区检索，旧回执不会把查询带回已否认的车区；续问自己显式给出车区时（即使恰好等于原车区）以该续问为准。继承来的停车时段等条件在换区后仍沿用，但是否满足由查询服务按新车区重新裁决，不满足时计入 `shared_hours_mismatch` 等过滤原因。`at` 晚于查询时刻的改口不影响该历史查询；旧改口在后续再次改口后重试，也不会把头版本改回去。

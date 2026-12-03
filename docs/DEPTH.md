# 小区共享车位续租入口实验的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“错峰续位”，查找当前有效叫法“共享车位续租”并保留位置。 | lexicon | `src/parkrenew/lease_intent/contracts.py` `src/parkrenew/lease_intent/phrases.py` `src/parkrenew/lease_intent/service.py` | `tests/test_lease_intent.py` |
| M2 目录增量与签发 | 停车规则管理员隔离坏行，签发或恢复老小区共享车位续租会话相关名册。 | stage、publish、restore | `src/parkrenew/lease_options/contracts.py` `src/parkrenew/lease_options/changes.py` `src/parkrenew/lease_options/service.py` | `tests/test_lease_options.py` |
| M3 准入和限制 | 剔除暂停续租的车位和可共享时间不足的入口。窗口与限制版本按请求时刻读取。 | restrictions | `src/parkrenew/permit_scope/contracts.py` `src/parkrenew/permit_scope/eligibility.py` `src/parkrenew/permit_scope/service.py` | `tests/test_permit_scope.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | renew | `src/parkrenew/renewal_recall/contracts.py` `src/parkrenew/renewal_recall/matching.py` `src/parkrenew/renewal_recall/service.py` | `tests/test_renewal_recall.py` |
| M5 特征兼容 | 按采样和到达双时点读取审核小时，并提供明确的目录兜底。 | observations | `src/parkrenew/tenure_signals/contracts.py` `src/parkrenew/tenure_signals/history.py` `src/parkrenew/tenure_signals/service.py` | `tests/test_tenure_signals.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排经过互斥分组的车位续租入口。 | renew | `src/parkrenew/renewal_trials/contracts.py` `src/parkrenew/renewal_trials/selection.py` `src/parkrenew/renewal_trials/service.py` | `tests/test_renewal_trials.py` |
| M7 签发和回读 | 生成经过互斥分组的车位续租入口的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/parkrenew/lease_handoff/contracts.py` `src/parkrenew/lease_handoff/audit.py` `src/parkrenew/lease_handoff/service.py` | `tests/test_lease_handoff.py` |
| M8 续问改口 | 续问沿前序回执继承车区与时段；车区改口按单调版本幂等生效，并在续问时解析出实际生效条件。 | amend、from_request | `src/parkrenew/turn_revision/contracts.py` `src/parkrenew/turn_revision/service.py` | `tests/test_turn_revision.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/parkrenew/lease_intent/service.py` | `tests/test_lease_intent.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/parkrenew/permit_scope/eligibility.py` | `tests/test_permit_scope.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/parkrenew/lease_options/service.py` | `tests/test_lease_options.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/parkrenew/renewal_recall/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/parkrenew/tenure_signals/history.py` | `tests/test_tenure_signals.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/parkrenew/renewal_recall/service.py` | `tests/test_renewal_recall.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/parkrenew/lease_intent/phrases.py` | `tests/test_lease_intent.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/parkrenew/renewal_recall/matching.py` | `tests/test_renewal_recall.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/parkrenew/renewal_recall/service.py` | `tests/test_renewal_recall.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/parkrenew/lease_handoff/audit.py` | `tests/test_lease_handoff.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-57 | 改口与续问并发、旧回执重试 | 旧车区被旧回执带回，或同一改口重复生效 | 改口按单调 revision 乐观并发并按 amend_id 幂等；续问解析时改口覆盖继承车区，显式车区优先 | `src/parkrenew/turn_revision/service.py` | `tests/test_turn_revision.py` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。

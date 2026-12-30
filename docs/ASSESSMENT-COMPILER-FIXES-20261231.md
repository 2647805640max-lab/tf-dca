# Assessment / Compiler 修复记录（2026-12-31）

基于 `a8aa08c` 的小范围修复，目标是先消除已确认的错误升级路径，并让上下文表达区分未来命题。

## 已修复

1. `assessment._scan()` 现在只在证据同时满足以下条件后，才允许它影响已核验计数：
   - 有非空 `source_id` 或 `locator`，且没有 `no_source` 标记；
   - `stance` 是 `supports` / `opposes`；
   - `verification` 不是 `failed` / `timeout` / `unparsed`；
   - 满足既有的 trusted + verified 判定口径。
2. `derive_legacy()` 生成 F 时，不再借用全局 `verification_status == "verified"`。
   只有本次扫描实际找到至少一条有效、已核验的反对证据，且 evidence_status 为 opposed，才投影为 F。
3. `context_compiler._has_verified()` 不再让无来源或非法 stance 的自报 verified 证据取得去重排序优势。
4. 已核验的未来命题在 core 区使用 `[T-未来]`，时间未知的已核验命题使用 `[T-时间未明确]`，避免模型把“已核验的未来计划”误读为“当前已经发生的事实”。
5. 增加回归测试，覆盖无来源 verified + 未核验 opposed、非法 stance verified + 未核验 opposed，以及未来命题的上下文标签。

## 重要的剩余边界

这次修复**没有把普通 evidence 字典里的 `trusted: true` 变成密码学或独立凭证认证**。它只确保结构无效的证据不能污染核验计数。

因此，当前 `assessment` 的 `trusted` 字段仍应被理解为“上游已完成信任判定的内部标记”，不能直接接受来自用户、RAG 文本或外部 JSON 的原始值。若要让 `compile_context()` 成为不可信输入的独立安全边界，下一步必须把 `verification_record` 校验和 assertion/source/claim 绑定正式接入 proposition evidence 路径；在该接入完成前，不应宣称这一层已独立完成来源认证。

## 验证

本分支新增/修改的测试：

```bash
python tests/test_assessment.py
python tests/test_context_compiler.py
python test_standalone.py
python e1_trust_boundary.py
```

当前通过 GitHub 文件 API 完成修改；本次会话未在仓库工作树中执行 Python 测试，因此不能把测试标记为已通过。合并前应在仓库环境运行以上命令。

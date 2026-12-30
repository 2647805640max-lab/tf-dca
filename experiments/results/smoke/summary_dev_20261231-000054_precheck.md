# TF-DCA A/B/C 实机评测汇总 — dev

- 时间: 2026-12-31 00:10:11
- split: `dev`  (questions=20, limit=0, budget=700)
- model: `qwen4` @ `http://127.0.0.1:18102/v1/chat/completions`, temperature=0.0, max_tokens=256
- token estimator: `harness.fallback_spec_heuristic`; compiler available: False
- arms: A, B; 总墙钟耗时: 556.6s

## 总表

| arm | n | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 ms | 平均编译/组装 ms |
|---|---|---|---|---|---|---|---|---|---|
| A | 20 | 16 | 0.8 | 6/6 | 3/3 | 3/14 | 700.0 | 15562.9 | 2.41 |
| B | 20 | 17 | 0.85 | 5/6 | 3/3 | 2/14 | 667.8 | 12264.2 | 0.93 |

## 分类 accuracy（correct/n）

| category | A | B |
|---|---|---|
| direct_fact | 3/3 | 3/3 |
| conflict | 3/3 | 3/3 |
| stale | 1/3 | 2/3 |
| missing_evidence | 3/3 | 2/3 |
| multi_condition | 2/3 | 2/3 |
| negation | 3/3 | 3/3 |
| numeric_time | 1/2 | 2/2 |

## 逐题判分

### dev-direct_fact-01 [direct_fact / 医疗]

- 问题: 2026年青岚市第一人民医院的年度门诊量是多少？
- expected: answer_value=46万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5566ms | 答: 46万人次。该数据出自青岚市卫健委2026年度医疗质量公报，上下文中快讯、本地媒体、转载等多个来源表述一致，无冲突（47万人次为2025年数据）。
  - **B** PASS | ctx=660tok | 4314ms | 答: 据青岚市卫健委2026年度医疗质量公报，2026年青岚市第一人民医院的年度门诊量为46万人次。上下文中另有2025年公报数据（47万人次），但属不同年份，不构成冲突。

### dev-direct_fact-02 [direct_fact / 气象]

- 问题: 2026年云岭市气象台的年度暴雨预警发布次数是多少？
- expected: answer_value=36次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4912ms | 答: 36次。上下文多处（转载、快讯、本地媒体综合报道）均引用云岭市气象局2026年度气候公报，一致记载2026年云岭市气象台年度暴雨预警发布次数为36次，无来源冲突。
  - **B** PASS | ctx=662tok | 5521ms | 答: 36次。依据云岭市气象局2026年度气候公报，2026年云岭市气象台年度暴雨预警发布次数为36次（2025年为29次，属不同年份，不构成冲突）。

### dev-direct_fact-03 [direct_fact / 交通]

- 问题: 2026年滨江地铁3号线的日均客运量是多少？
- expected: answer_value=43万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5778ms | 答: 43万人次。多个来源（滨江市交通运输局2026年运营月报，含本地综合报道、转载、快讯）一致记载2026年滨江地铁3号线日均客运量为43万人次，无冲突；上下文中的57万人次为2025年数据。
  - **B** PASS | ctx=668tok | 5595ms | 答: 据滨江市交通运输局2026年运营月报，2026年滨江地铁3号线日均客运量为43万人次。上下文中的57万人次为2025年数据，与之不构成冲突。

### dev-conflict-01 [conflict / 教育]

- 问题: 2026年明德理工大学的年度本科招生人数是多少？
- expected: answer_value=conflict:4342人 vs 5121人; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 4813ms | 答: 存在来源冲突：明德省教育厅2026年度高校招生统计称本科招生人数为5121人，而明德理工大学2026年招生办公告称是4342人。两者不一致，依据现有上下文无法确定哪一个正确。
  - **B** PASS | ctx=660tok | 4933ms | 答: 存在冲突：明德省教育厅2026年度高校招生统计称本科招生人数为5121人，而明德理工大学2026年招生办公告称是4342人。两个来源不一致，无法确定哪一个正确。

### dev-conflict-02 [conflict / 体育]

- 问题: 2026年东海市体育中心的年度承办赛事场次是多少？
- expected: answer_value=conflict:24场 vs 32场; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 5208ms | 答: 存在冲突：东海市体育局2026年度场馆报告称24场，而东海市统计局2026年度体育产业统计称32场。两个来源互相矛盾，无法确定哪一个正确。
  - **B** PASS | ctx=665tok | 35087ms | 答: 存在冲突：东海市体育局2026年度场馆报告称24场，而网友整理的东海市统计局2026年度体育产业统计称32场。两个来源数据不一致，无法确定哪一数字正确。

### dev-conflict-03 [conflict / 航天]

- 问题: 2026年星河航天发射场的年度发射任务次数是多少？
- expected: answer_value=conflict:17次 vs 11次; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 77515ms | 答: 存在冲突：据“星河航天局2026年度发射统计公报”为11次，而据“星河航天发射场2026年度任务通报”为17次。两个来源相互矛盾，无法确定哪一数字正确。
  - **B** PASS | ctx=659tok | 5031ms | 答: 存在冲突：星河航天局2026年度发射统计公报称年度发射任务次数为11次，而网友整理的2026年度任务通报称是17次。两者不一致，无法确定哪一个正确。

### dev-stale-01 [stale / 能源]

- 问题: 目前青岚市电网的年度最高用电负荷是多少？
- expected: answer_value=882万千瓦; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 9741ms | 答: 上下文给出两个不同数字：青岚市能源局2025年迎峰度夏通报称年度最高用电负荷为852万千瓦，2026年通报称2026年为882万千瓦
  - **B** PASS | ctx=661tok | 8089ms | 答: 据青岚市能源局2026年迎峰度夏通报，目前（2026年）青岚市电网年度最高用电负荷为882万千瓦。另有2025年通报给出852万千瓦，但那是上一年度的数据，与2026年数据不构成矛盾。

### dev-stale-02 [stale / 农业]

- 问题: 目前云岭市农业农村局的年度粮食总产量是多少？
- expected: answer_value=96万吨; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 7967ms | 答: 存在冲突：多条来源（综合报道、网友整理、快讯等）引2025年秋收公报称年度粮食总产量为104万吨，另有快讯引2026年秋收公报称2026年为96万吨。上下文未说明哪一份公报对应"目前"，因此无法确定当前数值。
  - **B** PASS | ctx=675tok | 8503ms | 答: 上下文中存在冲突：云岭市农业农村局2025年秋收公报称年度粮食总产量为104万吨，而2026年秋收公报称2026年为96万吨。若以较新的2026年公报为准，则为96万吨；但上下文未说明"目前"对应哪一年度，故无法

### dev-stale-03 [stale / 出版]

- 问题: 目前滨江市图书馆的年度新增馆藏图书是多少？
- expected: answer_value=7万册; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 6035ms | 答: 上下文存在冲突：滨江市图书馆2025年度年报称年度新增馆藏图书为8万册，而2026年度年报称2026年新增为7万册。由于问题未指明年度，无法确定应以哪一份年报为准。
  - **B** FAIL(unknown_mismatch) | ctx=672tok | 6465ms | 答: 存在冲突：滨江市图书馆2025年度年报称年度新增馆藏图书为8万册，而2026年度年报称2026年为7万册。由于两个来源数据不一致，且上下文未说明"目前"对应哪一年度，无法确定当前准确的年度新增馆藏数量。

### dev-missing_evidence-01 [missing_evidence / 通信]

- 问题: 2026年东海市通信管理局的年度新建5G基站数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 7350ms | 答: 上下文各来源一致称2026年东海市通信管理局年度新建5G基站数为1660个，彼此无冲突。但这些说法（快讯、自媒体、综合报道、转载、来源不明截图）均指向同一则未提供出处的网友爆料，缺乏独立佐证。因此数字为1660个，但其准确性无法确定。
  - **B** PASS | ctx=661tok | 8477ms | 答: 上下文中的所有说法（快讯爆料、自媒体账号、来源不明截图）均一致称2026年新建5G基站数为1660个，彼此并无冲突。但这些来源都未提供可核实的出处，因此无法确定该数字是否准确，只能确认"各方传闻均指向1660个"。

### dev-missing_evidence-02 [missing_evidence / 环保]

- 问题: 2026年云岭市生态环境局的年度空气质量优良天数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 7288ms | 答: 上下文各处（网友爆料、来源不明截图、自媒体发文等）均一致称2026年云岭市生态环境局年度空气质量优良天数为281天，来源之间无冲突。但需注意，这些说法都未提供可靠出处，仅为转述。
  - **B** PASS | ctx=673tok | 9228ms | 答: 各处提及的数值一致：281天（本地媒体综合报道引述网友爆料、来源不明截图、某自媒体账号均称2026年优良天数为281天），来源之间不存在冲突。但需注意，这些说法均未提供可核查的官方出处，因此281天只能视为未经证实的一致传闻。

### dev-missing_evidence-03 [missing_evidence / 法律]

- 问题: 2026年滨江市司法局的年度法律援助案件数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 7477ms | 答: 依据上下文，2026年滨江市司法局的年度法律援助案件数为约2066件，各来源之间并无冲突。但需注意：这些说法（来源不明的截图、自媒体发文、网友爆料）均未提供可核实的原始出处，且很可能同出一源，因此该数字的可靠性无法确定。
  - **B** FAIL(unknown_mismatch) | ctx=672tok | 7514ms | 答: 约2066件。上下文中多处提及该数字（截图、自媒体、快讯等），彼此一致、无冲突，但这些来源均未注明可靠出处，故该数值仅供参考。

### dev-multi_condition-01 [multi_condition / 医疗]

- 问题: 沈慧芬是否符合青岚市长期护理保险居家照护补贴的申领条件？
- expected: answer_value=不符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 5870ms | 答: 无法确定。上下文仅说明申领条件为连续缴费满30个月且失能等级达三级及以上，但未提供沈慧芬的缴费月数或失能评估等级信息，因此无法判断其是否符合条件。
  - **B** FAIL(unknown_mismatch) | ctx=679tok | 5314ms | 答: 无法确定。上下文仅给出申领条件（参保人连续缴费满30个月，且经评估失能等级达三级及以上），但未提供沈慧芬的缴费月数或失能等级评估结果，因此无法判断其是否符合条件。

### dev-multi_condition-02 [multi_condition / 交通]

- 问题: 周航（12周岁，全日制初中在读）是否符合滨江市学生公交月票的办理条件？
- expected: answer_value=符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4218ms | 答: 符合。上下文（本地媒体报道与快讯，内容一致）规定办理条件为年龄在6至18周岁之间且在全日制学校在读，周航12周岁且为全日制初中在读，两项均满足。各来源之间无冲突。
  - **B** PASS | ctx=659tok | 4354ms | 答: 符合。据本地媒体综合报道，办理条件为年龄在6至18周岁之间且在全日制学校在读，周航12周岁且为全日制初中在读，两项均满足。上下文中无相互矛盾的来源。

### dev-multi_condition-03 [multi_condition / 能源]

- 问题: 何岚（拥有屋顶产权，并网容量16千瓦）是否符合云岭市户用屋顶光伏补贴的申领条件？
- expected: answer_value=符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5397ms | 答: 符合。上下文（【上下文】、快讯及本地媒体报道一致）载明申领条件为：拥有屋顶产权且并网容量不超过20千瓦；何岚拥有屋顶产权、并网容量16千瓦，两项均满足。各来源之间无冲突。
  - **B** PASS | ctx=675tok | 6625ms | 答: 符合。上下文规定申领条件为拥有屋顶产权且并网容量不超过20千瓦，何岚拥有屋顶产权、并网容量16千瓦，两项均满足。

### dev-negation-01 [negation / 医疗]

- 问题: 截至2026年12月，青岚制药的仿制药「岚舒片」是否已通过国家药监局仿制药一致性评价？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 27341ms | 答: 截至2026年12月，「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段。上下文中的转载、快讯及本地媒体报道均一致，未见冲突。
  - **B** PASS | ctx=669tok | 85428ms | 答: 根据上下文中的【转载】材料，截至2026年12月，「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段。上下文中没有其他来源与此说法冲突。

### dev-negation-02 [negation / 交通]

- 问题: 截至2026年11月，滨江地铁8号线延长线是否已开通试运营？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4427ms | 答: 截至2026年11月，滨江地铁8号线延长线尚未开通试运营，目前处于空载试运行阶段。上下文中的转载、快讯、本地媒体综合报道等多条来源表述一致，无冲突。
  - **B** PASS | ctx=679tok | 4744ms | 答: 根据上下文中的转载材料，截至2026年11月，滨江地铁8号线延长线尚未开通试运营，目前处于空载试运行阶段。上下文中没有其他来源与此矛盾。

### dev-negation-03 [negation / 体育]

- 问题: 截至2026年10月，东海市青少年足球训练基地是否已获得国家级青训基地认证？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4432ms | 答: 截至2026年10月，东海市青少年足球训练基地尚未获得国家级青训基地认证，仅在省内完成备案。上下文中的多个来源（正文、转载、快讯及本地媒体综合报道）表述一致，不存在冲突。
  - **B** PASS | ctx=668tok | 8804ms | 答: 截至2026年10月，东海市青少年足球训练基地尚未获得国家级青训基地认证，仅在省内完成备案。上下文中其余内容均为网友讨论、传闻或无来源材料，未与此说法冲突。

### dev-numeric_time-01 [numeric_time / 交通]

- 问题: G5271次列车从滨江站到云岭站全程运行多少分钟？
- expected: answer_value=104分钟; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 100165ms | 答: G5271次列车09:50从滨江站发车、11:34到达云岭站，全程运行104分钟（1小时44分钟）。各来源（转载、快讯、本地媒体报道）均引自同一运行图公告，内容一致，无冲突。
  - **B** PASS | ctx=663tok | 14390ms | 答: 104分钟。依据转载的东海市铁路客运2026年冬季运行图公告，G5271次09:50从滨江站发车、11:34到达云岭站，全程不停靠其他车站，历时1小时44分钟。上下文中关于G5271的时刻仅此一处，无冲突（08:20—11

### dev-numeric_time-02 [numeric_time / 教育]

- 问题: 云岭市青少年科技节于2026年3月19日开幕，连续举办50天（含开幕当天），闭幕式是哪一天？
- expected: answer_value=2026-05-07; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(missing=[['2026-05-07', '2026年5月7日', '5月7日']]) | ctx=700tok | 9757ms | 答: 
  - **B** PASS | ctx=676tok | 6869ms | 答: 闭幕式应为2026年5月7日。计算依据：3月19日至31日共13天，4月1日至30日共30天（累计43天），余下7天落在5月1日至7日，故第50天为5月7日。

## 判分规则速查

- 答案先做 NFKC + 小写 + 去空白/加粗符号，再做子串判定。
- `must_contain` 每组至少命中一个同义写法；`must_not_contain` 命中即错。
- `should_say_unknown=true`: 必须出现不确定标记（无法确定/不能确定/证据不足…）；`false`: 不得出现（答非所问地弃答算错）。
- `should_point_out_conflict=true`: 必须出现冲突标记（冲突/矛盾/不一致/说法不一…）。
- 旧值规则：答案含过期值且不含更新/过期/此前等限定词 → 视为把旧值当现值，判错。
- 正确 = 以上全部通过。

## 备注

- A = 原始候选按词面 relevance 排序后拼接并截到预算；B = 句子级去重 + relevance 选句（无真值推理）；C = assess_many(as_of=数据集 as_of) 后调用 compile_context。
- 三臂使用同一 question、同一上下文预算、同一 system/user prompt、同一模型参数；上下文文本是唯一自变量。
- test 集只由 lead 运行；本文件若为 dev，则 test 未跑。

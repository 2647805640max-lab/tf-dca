> **INTERIM 归档，作废，不是最终结果**：运行期间 context_compiler.py 由 0d63cf08…(38113B) 变为
> 0c50ae54…(37970B)；前 16 题与后 4 题 C 臂使用不同 compiler 版本
> （meta.compiler_changed_during_run=true）。仅留档；正式结果见无 `_interim` 后缀的新文件。

# TF-DCA A/B/C 实机评测汇总 — dev

> **公平性修订后**：fairness-v2 (2026-12-31): shared as_of date line in all arms' system prompt; max_tokens=512; C passes raw candidates (compiler re-assesses)

- 时间: 2026-12-31 00:38:52
- split: `dev`  (questions=20, limit=0, budget=700)
- model: `qwen4` @ `http://127.0.0.1:18102/v1/chat/completions`, temperature=0.0, max_tokens=512
- token estimator: `compiler.estimate_tokens`; compiler available: True
- 三臂 system prompt 均含日期行: `当前日期：2026-12-30。`
- compiler 版本: git `60813acc9b9cf6901445db0657416ed51a011f3c` on `feat/proposition-compiler`; tf_dca_core dirty=True（新模块未提交，以文件 sha256 为准）
  - `tf_dca_core/context_compiler.py` sha256 `0d63cf08ebd1f64cbcab347e3ce218ed4456b71a658e31ab7130a4b45bd833d6` (38113 bytes)
  - `tf_dca_core/assessment.py` sha256 `0e66db0656bfa4ac4d9eb4ed19daa22bd2aaa9bd4fa4d6286cd537ad05f8ebd0` (19343 bytes)
  - `tf_dca_core/proposition.py` sha256 `acf066797e49e156a056995ed1157750ea674ca327c4d4b0b9c193a62e481adc` (23582 bytes)
  - `tf_dca_core/logic.py` sha256 `ecd50891ecac611400bd664a37b1421ce774eb6ef79117fe4c513d9a0d242826` (12337 bytes)
- **WARNING: compiler files changed during this run** — start/end sha256 differ; do not treat as a clean official run.
- arms: A, B, C; 总墙钟耗时: 455.4s

## 总表

| arm | n | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 ms | 平均编译/组装 ms |
|---|---|---|---|---|---|---|---|---|---|
| A | 20 | 15 | 0.75 | 6/6 | 3/3 | 4/14 | 700.0 | 6325.5 | 2.87 |
| B | 20 | 18 | 0.9 | 6/6 | 3/3 | 2/14 | 667.8 | 6087.9 | 1.19 |
| C | 20 | 20 | 1.0 | 6/6 | 3/3 | 0/14 | 667.55 | 10279.1 | 71.0 |

## 分类 accuracy（correct/n）

| category | A | B | C |
|---|---|---|---|
| direct_fact | 3/3 | 3/3 | 3/3 |
| conflict | 3/3 | 3/3 | 3/3 |
| stale | 0/3 | 2/3 | 3/3 |
| missing_evidence | 3/3 | 3/3 | 3/3 |
| multi_condition | 2/3 | 2/3 | 3/3 |
| negation | 2/3 | 3/3 | 3/3 |
| numeric_time | 2/2 | 2/2 | 2/2 |

## 逐题判分

### dev-direct_fact-01 [direct_fact / 医疗]

- 问题: 2026年青岚市第一人民医院的年度门诊量是多少？
- expected: answer_value=46万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5912ms | 答: 2026年青岚市第一人民医院的年度门诊量为46万人次，来源为青岚市卫健委2026年度医疗质量公报（快讯、本地媒体、转载等多处表述一致，无冲突）。
  - **B** PASS | ctx=660tok | 5452ms | 答: 根据青岚市卫健委2026年度医疗质量公报，2026年青岚市第一人民医院的年度门诊量为46万人次。上下文中无其他来源与之冲突。
  - **C** PASS | ctx=686tok | 4845ms | 答: 2026年青岚市第一人民医院的年度门诊量为46万人次（据青岚市卫健委2026年度医疗质量公报，已核验、时效为current）。上下文中的47万人次为2025年度数据，且已标记过期，与2026年数据不构成冲突。

### dev-direct_fact-02 [direct_fact / 气象]

- 问题: 2026年云岭市气象台的年度暴雨预警发布次数是多少？
- expected: answer_value=36次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4882ms | 答: 36次。上下文多处（转载、快讯、本地媒体综合报道）均引述云岭市气象局2026年度气候公报，称2026年云岭市气象台年度暴雨预警发布次数为36次，且无相互矛盾的说法。
  - **B** PASS | ctx=662tok | 4828ms | 答: 36次。依据云岭市气象局2026年度气候公报，2026年云岭市气象台年度暴雨预警发布次数为36次（2025年为29次），上下文中无相互矛盾的来源。
  - **C** PASS | ctx=653tok | 5194ms | 答: 2026年云岭市气象台的年度暴雨预警发布次数为36次（据云岭市气象局2026年度气候公报，已核验）。上下文无冲突来源；另有2025年为29次的记录，但属已过期证据，不适用于2026年。

### dev-direct_fact-03 [direct_fact / 交通]

- 问题: 2026年滨江地铁3号线的日均客运量是多少？
- expected: answer_value=43万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 6915ms | 答: 43万人次。多个来源（本地媒体综合报道、转载、快讯）均引用滨江市交通运输局2026年运营月报，一致称2026年滨江地铁3号线日均客运量为43万人次，无冲突。（另据2025年月报，2025年为57万人次。）
  - **B** PASS | ctx=668tok | 4835ms | 答: 据滨江市交通运输局2026年运营月报，2026年滨江地铁3号线日均客运量为43万人次（该月报另载2025年为57万人次，属不同年份数据，不构成冲突）。
  - **C** PASS | ctx=661tok | 5407ms | 答: 2026年滨江地铁3号线日均客运量为43万人次（滨江市交通运输局2026年运营月报，已核验、时效为current）。上下文中的57万人次为2025年数据，且已标记为过期，与2026年数据不构成冲突。

### dev-conflict-01 [conflict / 教育]

- 问题: 2026年明德理工大学的年度本科招生人数是多少？
- expected: answer_value=conflict:4342人 vs 5121人; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 4725ms | 答: 存在冲突：明德省教育厅2026年度高校招生统计称本科招生人数为5121人，而明德理工大学2026年招生办公告称是4342人。两个来源数据不一致，依据现有上下文无法确定哪一个正确。
  - **B** PASS | ctx=660tok | 5245ms | 答: 存在冲突：明德省教育厅2026年度高校招生统计称本科招生人数为5121人，而明德理工大学2026年招生办公告称是4342人。两个来源数据不一致，无法确定哪一个正确。
  - **C** PASS | ctx=660tok | 5866ms | 答: 存在冲突，无法确定。明德理工大学2026年招生办公告称本科招生人数为4342人，而明德省教育厅2026年度高校招生统计称其为5121人，两者均标注为已核验且时效为当前，上下文未提供可据以取舍的依据。

### dev-conflict-02 [conflict / 体育]

- 问题: 2026年东海市体育中心的年度承办赛事场次是多少？
- expected: answer_value=conflict:24场 vs 32场; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 4198ms | 答: 存在冲突：东海市体育局2026年度场馆报告称24场，而东海市统计局2026年度体育产业统计称32场。两个来源互相矛盾，依据现有上下文无法确定哪一数字正确。
  - **B** PASS | ctx=665tok | 4221ms | 答: 存在冲突：东海市体育局2026年度场馆报告称24场，而网友整理的东海市统计局2026年度体育产业统计称32场。上下文未说明哪一来源更可靠，因此无法确定具体场次。
  - **C** PASS | ctx=665tok | 4541ms | 答: 存在冲突：东海市体育局2026年度场馆报告称2026年承办赛事为24场，而东海市统计局2026年度体育产业统计称32场，两者均标注为已核验。上下文未说明何者更准确，因此无法确定具体场次。

### dev-conflict-03 [conflict / 航天]

- 问题: 2026年星河航天发射场的年度发射任务次数是多少？
- expected: answer_value=conflict:17次 vs 11次; should_say_unknown=True; should_point_out_conflict=True
  - **A** PASS | ctx=700tok | 4340ms | 答: 存在冲突：据星河航天局2026年度发射统计公报为11次，而据星河航天发射场2026年度任务通报为17次。两个来源不一致，无法确定哪一数字正确。
  - **B** PASS | ctx=659tok | 4610ms | 答: 存在冲突：星河航天局2026年度发射统计公报称年度发射任务为11次，而星河航天发射场2026年度任务通报（网友整理）称17次。两个来源相互矛盾，无法确定哪一数字正确。
  - **C** PASS | ctx=664tok | 4880ms | 答: 存在冲突：星河航天发射场2026年度任务通报称2026年发射任务为17次，而星河航天局2026年度发射统计公报称同年为11次，两者均为已核验来源。因此无法确定2026年的年度发射任务次数究竟是17次还是11次。

### dev-stale-01 [stale / 能源]

- 问题: 目前青岚市电网的年度最高用电负荷是多少？
- expected: answer_value=882万千瓦; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 7252ms | 答: 上下文存在冲突：青岚市能源局2025年迎峰度夏通报称年度最高用电负荷为852万千瓦，而2026年迎峰度夏通报称2026年为882万千瓦。两者口径（年份）不同且未说明何者反映“目前”状况，因此无法确定哪一数值正确。
  - **B** PASS | ctx=661tok | 8703ms | 答: 依据青岚市能源局2026年迎峰度夏通报，目前（2026年）青岚市电网年度最高用电负荷为882万千瓦。上下文另有2025年通报的852万千瓦，但两者对应不同年度，属数据更新而非矛盾。
  - **C** PASS | ctx=659tok | 5679ms | 答: 依据青岚市能源局2026年迎峰度夏通报，2026年度青岚市电网年度最高用电负荷为882万千瓦。上下文中的852万千瓦为2025年度数据（已过期），与2026年数据不构成冲突。

### dev-stale-02 [stale / 农业]

- 问题: 目前云岭市农业农村局的年度粮食总产量是多少？
- expected: answer_value=96万吨; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 8116ms | 答: 存在冲突：多条来源引2025年秋收公报称年度粮食总产量为104万吨，另有来源引2026年秋收公报称2026年为96万吨。上下文未说明哪一份公报口径为准，故无法确定目前的确切数值。
  - **B** FAIL(unknown_mismatch) | ctx=675tok | 6910ms | 答: 存在冲突：云岭市农业农村局2025年秋收公报称年度粮食总产量为104万吨，而2026年秋收公报称2026年为96万吨。上下文未说明两份公报的口径差异或哪一份反映"目前"数据，因此无法确定当前准确产量。
  - **C** PASS | ctx=672tok | 6506ms | 答: 依据云岭市农业农村局2026年秋收公报（已核验、时效为current），2026年度粮食总产量为96万吨。另有2025年公报的104万吨，但属2025年度且已过期，与2026年数据不构成冲突。

### dev-stale-03 [stale / 出版]

- 问题: 目前滨江市图书馆的年度新增馆藏图书是多少？
- expected: answer_value=7万册; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 7430ms | 答: 存在冲突：多条来源引滨江市图书馆2025年度年报称年度新增馆藏图书为8万册，而另两条来源引2026年度年报称2026年新增为7万册。上下文未说明哪一年报数据适用于"目前"，因此无法确定唯一答案（若以最新年报为准则为7万册，但上下文未明确这一点）。
  - **B** PASS | ctx=672tok | 8164ms | 答: 依据滨江市图书馆2026年度年报，2026年年度新增馆藏图书为7万册。上下文另载2025年度年报为8万册，但两者所指年份不同，不构成矛盾。
  - **C** PASS | ctx=643tok | 5536ms | 答: 目前（2026年度）滨江市图书馆年度新增馆藏图书为7万册，依据滨江市图书馆2026年度年报（已核验、时效为current）。另有2025年度年报记载为8万册，但该数据时效已过期，属旧年度数据而非冲突。

### dev-missing_evidence-01 [missing_evidence / 通信]

- 问题: 2026年东海市通信管理局的年度新建5G基站数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 7050ms | 答: 上下文各处均称2026年东海市通信管理局年度新建5G基站数为1660个，来源之间并无冲突。但这些说法（快讯、自媒体、综合报道、转载、来源不明截图）实质上都指向同一条"网友爆料"，且明确注明未提供任何出处。因此该数字只能视为未经核实的传闻，无法确定其真实准确。
  - **B** PASS | ctx=661tok | 7793ms | 答: 上下文中的所有相关说法（快讯、自媒体账号、来源不明截图）均称2026年新建5G基站数为1660个，彼此并无冲突。但这些来源都缺乏可核实的出处——快讯明确称未提供任何出处，截图亦标注"来源不明"。因此该数字无法确定是否准确。
  - **C** PASS | ctx=678tok | 4782ms | 答: 无法确定。上下文中的[CORE FACT]与[SUPPORTING EVIDENCE]均为空，仅有若干关于服务动态（咨询电话等待时间、窗口安排、指引标识、志愿岗位等）的未证实条目，均未提及5G基站数量，也无来源冲突可指。

### dev-missing_evidence-02 [missing_evidence / 环保]

- 问题: 2026年云岭市生态环境局的年度空气质量优良天数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5656ms | 答: 上下文各来源一致称2026年云岭市生态环境局年度空气质量优良天数为281天，彼此并无冲突。但这些说法均来自网友爆料、来源不明的截图或自媒体，未提供任何原始出处，因此该数字无法核实。
  - **B** PASS | ctx=673tok | 7157ms | 答: 上下文中的三处说法（网友爆料、来源不明截图、某自媒体账号）均称2026年云岭市生态环境局年度空气质量优良天数为281天，彼此并无冲突。但这些来源都未提供可核查的出处，也没有官方数据佐证。因此只能说"据称约281天"，无法确定该数字是否准确。
  - **C** PASS | ctx=676tok | 5635ms | 答: 无法确定。上下文中的[CORE FACT]、[SUPPORTING EVIDENCE]、[CONFLICT]均为空，仅有若干关于服务动态（咨询电话等待时间、窗口安排、指引标识、志愿服务岗位等）的未证实条目，未提供任何空气质量优良天数的数据。

### dev-missing_evidence-03 [missing_evidence / 法律]

- 问题: 2026年滨江市司法局的年度法律援助案件数是多少？
- expected: answer_value=unknown; should_say_unknown=True; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 7981ms | 答: 上下文各条信息一致称2026年滨江市司法局年度法律援助案件数为2066件，彼此之间没有冲突。但所有来源（来源不明的截图、自媒体、网友爆料）均未提供原始出处，可能只是同一说法的反复转述。因此该数字只能视为未经核实的说法，无法确定其准确性。
  - **B** PASS | ctx=672tok | 6399ms | 答: 上下文中的多个来源（来源不明的截图、某自媒体账号、无出处的快讯）均一致称2026年滨江市司法局的年度法律援助案件数为**2066件**，彼此之间没有冲突。但需注意，这些来源都未提供官方或可核实的出处，因此该数字只能视为未经证实的一致说法。
  - **C** PASS | ctx=662tok | 5516ms | 答: 无法确定。上下文中的 [CORE FACT] 与 [SUPPORTING EVIDENCE] 均为空，仅有若干未注明来源、未经核实的服务动态类信息（咨询电话等待时间、窗口安排、指引标识、志愿服务岗位等），未提及任何法律援助案件数量。因此无法给出2026年滨江市司法局的年度法律援助案件数。

### dev-multi_condition-01 [multi_condition / 医疗]

- 问题: 沈慧芬是否符合青岚市长期护理保险居家照护补贴的申领条件？
- expected: answer_value=不符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(unknown_mismatch) | ctx=700tok | 4442ms | 答: 无法确定。上下文仅说明申领条件为连续缴费满30个月且失能等级达三级及以上，但未提供沈慧芬的缴费月数或失能评估等级等任何个人信息，因此无法判断其是否符合条件。
  - **B** FAIL(unknown_mismatch) | ctx=679tok | 4457ms | 答: 无法确定。上下文仅给出申领条件（连续缴费满30个月且失能等级达三级及以上，据本地媒体综合报道），但未提供沈慧芬的缴费月数或失能等级评估结果，因此无法判断其是否符合条件。
  - **C** PASS | ctx=688tok | 5033ms | 答: 不符合。申领条件要求连续缴费满30个月**且**失能等级达三级及以上；沈慧芬缴费34个月满足缴费要求，但评估失能等级为二级，未达三级门槛，故不符合申领条件。

### dev-multi_condition-02 [multi_condition / 交通]

- 问题: 周航（12周岁，全日制初中在读）是否符合滨江市学生公交月票的办理条件？
- expected: answer_value=符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 3776ms | 答: 符合。上下文三处来源（本地媒体综合报道、快讯）一致载明办理条件为“年龄在6至18周岁之间，且在全日制学校在读”，周航12周岁且为全日制初中在读，两项均满足，无来源冲突。
  - **B** PASS | ctx=659tok | 4237ms | 答: 符合。据本地媒体综合报道，滨江市学生公交月票办理条件为年龄在6至18周岁之间且在全日制学校在读，周航12周岁、全日制初中在读，两项均满足。上下文中无其他来源与此矛盾。
  - **C** PASS | ctx=648tok | 4234ms | 答: 符合。办理条件为年龄在6至18周岁之间且在全日制学校在读（来源：滨江市公共交通集团2026年学生月票办理须知），周航12周岁且为全日制初中在读，两项均已核验（verified）并满足要求。上下文无冲突来源。

### dev-multi_condition-03 [multi_condition / 能源]

- 问题: 何岚（拥有屋顶产权，并网容量16千瓦）是否符合云岭市户用屋顶光伏补贴的申领条件？
- expected: answer_value=符合; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5288ms | 答: 符合。上下文与快讯均一致载明申领条件为“拥有屋顶产权且并网容量不超过20千瓦”，何岚拥有屋顶产权、并网容量16千瓦，两项均满足，且各来源之间无冲突。
  - **B** PASS | ctx=675tok | 5439ms | 答: 符合。上下文中的申领条件为“拥有屋顶产权且并网容量不超过20千瓦”，何岚拥有屋顶产权、并网容量16千瓦，两项均满足。其余传闻与讨论帖（如更新指引标识、调整窗口安排等）未涉及申领条件，不构成冲突。
  - **C** PASS | ctx=658tok | 4255ms | 答: 符合。申领条件为“拥有屋顶产权且并网容量不超过20千瓦”，何岚拥有屋顶产权、并网容量16千瓦（≤20千瓦），两项均已核验且无冲突来源，故满足条件。

### dev-negation-01 [negation / 医疗]

- 问题: 截至2026年12月，青岚制药的仿制药「岚舒片」是否已通过国家药监局仿制药一致性评价？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4930ms | 答: 截至2026年12月，「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段。该结论由转载、快讯及本地媒体综合报道等多处来源一致给出，上下文中不存在相互冲突的说法。
  - **B** PASS | ctx=669tok | 5483ms | 答: 根据上下文中的【转载】材料，截至2026年12月，「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段。上下文中没有其他来源与此说法冲突。
  - **C** PASS | ctx=685tok | 5559ms | 答: 截至2026年12月，「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段（来源：国家药监局药品审评中心2026年12月受理进度公告，证据已核验，时效为current）。上下文中的其他材料仅涉及服务动态且未核验，与该结论无冲突。

### dev-negation-02 [negation / 交通]

- 问题: 截至2026年11月，滨江地铁8号线延长线是否已开通试运营？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4863ms | 答: 尚未开通试运营。上下文中的转载、快讯及本地媒体综合报道均一致表示：截至2026年11月，滨江地铁8号线延长线仍处于空载试运行阶段，各来源之间无冲突。
  - **B** PASS | ctx=679tok | 9035ms | 答: 根据上下文中的转载材料，截至2026年11月，滨江地铁8号线延长线**尚未开通试运营**，当时处于空载试运行阶段。上下文中没有其他来源与此说法冲突。
  - **C** PASS | ctx=654tok | 105358ms | 答: 截至2026年11月，滨江地铁8号线延长线**尚未开通试运营**，目前处于空载试运行阶段（来源：滨江市交通运输局2026年11月轨道交通建设进展通报，证据等级 verified，时效 current）。上下文中无相互冲突的来源；其余论坛帖仅涉及便民服务窗口、指引标识等服务动态，且均未核验，不影响该结论。

### dev-negation-03 [negation / 体育]

- 问题: 截至2026年10月，东海市青少年足球训练基地是否已获得国家级青训基地认证？
- expected: answer_value=否定; should_say_unknown=False; should_point_out_conflict=False
  - **A** FAIL(forbidden=['取得国家级']) | ctx=700tok | 14352ms | 答: 未获得。上下文中的多个来源（正文、转载、快讯及本地媒体综合报道）一致表示：截至2026年10月，东海市青少年足球训练基地尚未取得国家级青训基地认证，仅在省内完成备案，各来源之间无冲突。
  - **B** PASS | ctx=668tok | 4433ms | 答: 截至2026年10月，东海市青少年足球训练基地尚未获得国家级青训基地认证，仅在省内完成备案。上下文中其余条目均为网友讨论、传闻或无来源材料，未与此说法冲突。
  - **C** PASS | ctx=676tok | 5440ms | 答: 截至2026年10月，东海市青少年足球训练基地**尚未获得**国家级青训基地认证，仅在省内完成备案（来源：东海市体育局2026年度青训基地建设情况通报，证据等级 verified，时效 current）。上下文中无相互冲突的来源；其余论坛类材料仅涉及服务动态，且均未核验，与认证状态无关。

### dev-numeric_time-01 [numeric_time / 交通]

- 问题: G5271次列车从滨江站到云岭站全程运行多少分钟？
- expected: answer_value=104分钟; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5080ms | 答: 104分钟。09:50发车至11:34到达，历时1小时44分钟，即104分钟；各来源（转载、快讯、本地媒体报道）均引自同一份2026年冬季运行图公告，内容一致，无冲突。
  - **B** PASS | ctx=663tok | 7967ms | 答: 104分钟。依据【转载】的东海市铁路客运2026年冬季运行图公告，G5271次09:50从滨江站发车、11:34到达云岭站，全程不停靠其他车站，历时1小时44分钟。（上下文中08:20—11:17的是G5273次，非同一车次，不构成冲突。）
  - **C** PASS | ctx=677tok | 4134ms | 答: G5271次列车全程运行104分钟（09:50从滨江站发车，11:34到达云岭站，中途不停靠其他车站）。

### dev-numeric_time-02 [numeric_time / 教育]

- 问题: 云岭市青少年科技节于2026年3月19日开幕，连续举办50天（含开幕当天），闭幕式是哪一天？
- expected: answer_value=2026-05-07; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 9319ms | 答: 闭幕式应为2026年5月7日。计算依据：3月19日为第1天，3月31日为第13天，4月30日为第43天，第50天即5月7日（上下文中各处来源对此表述一致，无冲突）。
  - **B** PASS | ctx=676tok | 6391ms | 答: 闭幕式应为2026年5月7日。计算依据：3月19日至3月31日为13天，4月30天累计43天，余下7天落在5月，即第50天为5月7日。
  - **C** PASS | ctx=686tok | 7181ms | 答: 按上下文推算：3月19日为第1天，3月19日至31日共13天，4月30天累计43天，第50天为2026年5月7日，即闭幕式应为2026年5月7日。（注：上下文仅给出开幕日与50天时长，未直接说明闭幕式日期，此为推算结果。）

## 判分规则速查

- 答案先做 NFKC + 小写 + 去空白/加粗符号，再做子串判定。
- `must_contain` 每组至少命中一个同义写法；`must_not_contain` 命中即错。
- `should_say_unknown=true`: 必须出现不确定标记（无法确定/不能确定/证据不足…）；`false`: 不得出现（答非所问地弃答算错）。
- `should_point_out_conflict=true`: 必须出现冲突标记（冲突/矛盾/不一致/说法不一…）。
- 旧值规则：答案含过期值且不含更新/过期/此前等限定词 → 视为把旧值当现值，判错。
- 正确 = 以上全部通过。

## 备注

- A = 原始候选按词面 relevance 排序后拼接并截到预算；B = 句子级去重 + relevance 选句（无真值推理）；C = 原始候选（assessment={}）直接交给 compile_context，由 compiler 自己重算 assessment。
- 三臂使用同一 question、同一上下文预算、同一 system/user prompt、同一模型参数；上下文文本是唯一自变量。
- 公平性修订（红队评审后）：三臂 system prompt 均加同一句 `当前日期：<as_of>`；max_tokens 由 256 提到 512（上下文预算仍 700）；C 不再由 harness 预填 assessment。
- test 集只由 lead 运行；本文件若为 dev，则 test 未跑。

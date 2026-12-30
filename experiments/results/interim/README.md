# INTERIM 归档（中间记录，不作最终结论）

本目录有两轮 dev 20×3 中间记录，均**不是最终结果**：

## 1) `*_interim.json` / `*_interim.md`（2026-12-31 00:31–00:40）— 混合 compiler 版本，作废
- 运行开始时 `tf_dca_core/context_compiler.py` = 38113 bytes / sha256 `0d63cf08ebd1f64cbcab347e3ce218ed4456b71a658e31ab7130a4b45bd833d6`（红队 4 缺陷修复版）；
- 运行中（00:35:55）compiler 在修 X6 时把该文件改为 37970 bytes / sha256 `0c50ae54795d96a9d4bfbc12c444318c724cbc1ce3392bbda030d93a0b521791`；
  前 16 题 C 用旧版（`context_meta.compiler_sha256 = 0d63cf08…`），后 4 题（negation-02/03、numeric_time-01/02）用新版；
- 所以 `meta.compiler_changed_during_run=true`、`compiler_version_end != compiler_version`。
- 文件：`ab_dev_20261231-003117_interim.json`（60 条）、`summary_dev_20261231-003117_interim.md`。A 0.75 / B 0.90 / C 1.00。

## 2) `*_interim-1a4bd25c.*`（2026-12-31 00:44:33–00:50:25）— clean run，但 C 暴露 verified-core 饥饿缺陷
- `context_compiler.py` 40243 bytes sha256 `1a4bd25cb2db16eabec0726c6feaf2a6827eeaa965072a4e9d60daea309568b9`，运行期间未变
  （`meta.compiler_changed_during_run=false`，start==end）。
- A 16/20 0.80；B 19/20 0.95；C 19/20 0.95。C 唯一失败 `dev-multi_condition-01`：counts `{core:0,support:5,supplement:1}`，
  两条 verified core 事实 P-04（缴费34个月，rel .269，score .738）/ P-06（失能二级，rel .077，score .604）被 budget 丢弃，
  5 条未核验噪声（rel .538–.577，score .744–.763）先填满 700 预算。compiler 随后修 “protected pass：verified core/constraint 先选”。
- 文件：`ab_dev_20261231-004433_interim-1a4bd25c.json`（60 条）、`summary_dev_20261231-004433_interim-1a4bd25c.md`、
  `RESULTS-dev-1a4bd25c-interim.md`。

另有一次 2026-12-31 00:41 左右启动的 run 在 compiler 改为 `1a4bd25c…` 时被中止，未落盘。

最新（含上述缺陷修复）的正式结果见 `results/ab_dev_<新时间戳>.json`（无 `_interim`/`_prefix` 后缀）与 `results/RESULTS-dev.md`。

test 集未运行。

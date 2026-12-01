# Farewatch · 飞猪机票观察

## 旅客网页开发版

在同一个网页输入出发地、目的地和出发日期，查询飞猪实际报价。可以按航班号筛选，一次勾选多条航班或中转组合，在「我的监测」中查看逐次报价、最近变动和历史最低价。

开发环境需要 Python 3.9+ 和 Google Chrome。在项目目录运行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m farewatch.web
```

用浏览器打开 `http://127.0.0.1:18762/`。服务绑定本机回环地址。第一次搜索会打开无头 Chrome 查询飞猪，同一航线和出发日五分钟内的搜索共享采集结果。选择航班后，后台每两小时复查一次，已过出发日的任务自动停止。关闭网页后服务进程继续工作，电脑休眠或服务进程退出期间暂停采集，重启后恢复到期任务。

监测清单和历史保存在 SQLite 中，默认位置为 `local-data/fares.sqlite3`，用 `--db` 可以更换路径。清单通过本浏览器的 Cookie 识别。清除 Cookie 或换设备会得到另一份清单。

在「我的监测 → 钉钉降价提醒 → 设置群机器人」填写 Webhook。如果机器人使用关键词，设置为「机票监测」。使用加签时同时填写加签密钥。勾选「启用降价提醒」，保存后点击「向群里发送测试消息」检查是否送达。每个浏览器分别配置自己的机器人，适用于该清单中已关注和新增的全部航班。采集到低于该航班自关注以来最低票面价的报价时发送消息，同价复查保持安静。面板显示最近一次测试或降价通知的发送结果，可以暂停提醒或移除机器人。

机器人凭据由本机服务加密保存。数据库旁边的 `.robot-key` 文件是解密密钥，备份或迁移时需与数据库一起私密保管。以下 GitHub Actions 与 Pages 说明适用于独立的云端个人监测和公开演示。

换一天出发，能省多少票面价？直飞航班有没有比昨天便宜？Farewatch 用同一次航班列表回答两个问题，同时保留中转组合的每一段。公开作品用独立编写的模拟报价复现整个分析流程。

## 体验演示

[打开机票走势演示](https://ricardo-kaka1.github.io/farewatch/)。也可以在本机运行以下命令，然后用浏览器打开 `dist/index.html`。生成演示只需要 Python 3.9 或以上版本。

```sh
python3 -m farewatch.demo
```

选择一个出发日，查看全航线的最低票面价。点击行程表中的航班号，可以看到该航班或中转组合自己的走势。演示中第二个出发日的最后一次查询模拟超时，页面仍显示最近成功采集的时间和报价。展开「逐次报价」可以核对每个观测点。

## 从页面到价格走势

1. **确认查的是哪条航线。** 采集器打开飞猪单程搜索页，复核页面表单中的出发地、目的地与出发日，同时检查页面标示的费用口径。
2. **把价格和行程绑定。** 程序只读取航班结果列表中的行程卡片。中转组合按所有航段的航班号及顺序跟踪，跨午夜的起降保留日期。同一组合有多个报价时取本轮最低值。侧栏和日历推荐价无法进入结果集。
3. **分别比较历史低价。** 每个出发日独立维护全航线和关注航班的历史最低票面价。首次出现建立基准；之后严格低于历史最低值才产生提醒。同一出发日的多个新低合并成一条钉钉消息。
4. **保留采集失败和缺失信息。** 历史记录包含实际采集时间、各段起降、票面价及页面单列的机建燃油。税费未列明时显示「待确认」。查询失败会留下单独记录，趋势图在这里断开。价格用于比较，实际支付金额以结算页为准。

## 私有部署

公开仓库只发布程序和模拟数据。另建私有仓库保存程序，在默认分支放入自己的 `monitor.json`。下面的配置仅为格式示例。

```json
{
  "title": "成都 → 厦门",
  "origin": "TFU",
  "destination": "XMN",
  "dates": ["2028-03-17", "2028-03-18"],
  "watch": ["DE1201", "DE2072+DE3013"]
}
```

- 在私有仓库中用 `git add -f monitor.json` 首次跟踪配置。工作流会将历史写入 `history/出发地-目的地/出发日.json`，提交到私有默认分支。该分支需要允许本仓库 Actions 写入。并发查询串行执行，同一 Actions run 重试时复用已经成功保存的日期。
- 运行 **Actions → Private fare monitor → Run workflow → probe**。验收检查每个有效日期均有报价、每个日期包含关注样例、所有日期合计至少有一条中转组合。云端页面加载失败时，查看日志和可下载的 `private-fare-report`。报告解压后可离线打开。
- 在私有仓库的 **Settings → Secrets and variables → Actions** 添加 Secret `DINGTALK_WEBHOOK`。使用加签机器人的话，同时添加 `DINGTALK_SECRET`。采用关键词校验时，消息包含「机票监测」。用 `test-message` 模式发送一条带虚构价格的投递测试。
- 确认云端验收和群内收件后，将 Actions **Variable** `MONITOR_ENABLED` 设为 `true`。工作流按 UTC 偶数小时的第 17 分钟触发，每日计划 12 轮。任务可能延迟，报告显示采集时刻。北京时间已过的出发日会被跳过；全部过期后不再安装采集依赖或访问飞猪。
- 可用 Actions 显示的整次作业耗时向上取整到分钟，再乘以 12 和剩余监测天数，估算私有 Linux 运行器用量。网页协议或访问条件变化可能导致采集失败。[GitHub 定时任务](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [Actions 计费](https://docs.github.com/en/actions/concepts/billing-and-usage)

通知先将待发送记录提交到私有分支，再调用钉钉。明确被拒绝的消息可在下次运行重试。若请求发出后连接中断，记录会标为 `unconfirmed`；进程意外终止时可能留下 `claimed`。为免重复发送，这两种状态须先核对群消息，确认未收到后再将对应状态改为 `pending`。

## 本机运行和验证

安装 Python 3.9+、Google Chrome 和 Python 依赖，准备私有配置。以下命令在项目根目录执行。

```sh
python3 -m pip install -r requirements.txt
python3 -m farewatch.cli collect --probe
python3 -m farewatch.cli report
BROWSER_TESTS=1 python3 -m unittest discover -s tests -v
```

本机验收通过全部 13 项测试，覆盖跨午夜中转、税费缺失、错误航线、侧栏低价、同价复查、新低合并、失败后恢复、钉钉签名及回执，以及桌面和手机宽度的报告交互。浏览器测试使用独立 HTML 样本，可重复运行。钉钉测试使用模拟回执，真实群的投递状态以私有工作流和群内收件为准。公开仓库的 `Public portfolio` 工作流运行测试，然后只将从模拟数据构建的 `dist/` 部署到 Pages。在公开仓库 **Settings → Pages → Source** 选择 **GitHub Actions**。

## 参考与实现

参考项目把一次检索中的航班明细同时用于航线与单班分析，并提供自托管服务和钉钉推送。本项目借鉴这一思路，独立实现飞猪可见行程卡片解析、按出发日的历史比较、可重跑的 Actions 工作流，以及私有报告和公开样本共用的离线展示页。[参考项目 ticket-monitoring](https://github.com/dengmeiluan/ticket-monitoring)

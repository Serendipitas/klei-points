# 科雷点别错过（独立站版）

饥荒联机版（Don't Starve Together）科雷点 / 线轴领取提醒网页。
纯静态站 + GitHub Actions 每日自动检查新链接，**不依赖任何服务器**，
账号封了也不受影响——它活在你自己的 GitHub 仓库里。

## 它能做什么

- 待领取列表：去领取（直达 Klei）、复制链接、标记已领；截止日胶囊变色提醒
- 已领取按领取时间倒序、已过期折叠、到期自动过期、恢复未领
- 手动添加链接（粘贴完整链接或只填链接码）
- 每天北京时间 10:05 自动抓 Klei 论坛 / Steam 新闻 / Reddit，有新链接自动加进列表
- 手机 + 桌面适配，暗色跟随系统

## 局限（先说清）

- **领取状态存在浏览器本地**（localStorage），换设备/换浏览器不共享，清缓存会丢状态。
  链接列表本身在仓库里，不丢。
- **自动检查可能漏报**：新链接首发在直播/社交媒体时脚本搜不到；
  也判断不了链接是否已失效（截止日靠手动填）。宁缺毋滥，不会加假链接。
- 脚本猜的数量/标题可能不准（猜不到就留空/用链接码），可在 `data/rewards.json` 手改。

## 部署到 GitHub Pages（一次性，约 3 分钟）

1. 在 GitHub 新建一个仓库（名字随意，如 `klei-points`），把本目录所有文件传上去
   （网页端：仓库页 `Add file → Upload files`，把文件拖进去；注意 `.github` 文件夹也要传）。
2. 仓库 `Settings → Pages`：Source 选 **Deploy from a branch**，
   Branch 选 `main`、目录选 `/ (root)`，保存。
3. 等 1–2 分钟，页面上方会出现网址，形如
   `https://你的用户名.github.io/klei-points/`，浏览器打开就是网站。
4. 仓库 `Settings → Actions → General`：确认 Actions 已启用；
   Workflow permissions 选 **Read and write permissions**（脚本要提交新链接）。
5. （可选验证）`Actions` 页签 → 「每日检查科雷点新链接」→ `Run workflow` 手动跑一次，
   绿了就说明自动检查通了。

之后什么都不用管：每天 10:05 脚本自己跑，有新链接自动提交，
Pages 随之更新，你刷新网页就能看到标「新」的条目。

## 本地预览

不要直接双击 `index.html`（浏览器会拦本地数据文件）。在目录里起个小服务器：

```bash
python3 -m http.server 8000
# 浏览器打开 http://localhost:8000
```

## 数据格式（data/rewards.json）

```json
{
  "version": 1,
  "updatedAt": "2026-12-24",
  "rewards": [
    {
      "code": "HappyHolidays2026",
      "title": "冬季盛宴节日礼",
      "kind": "points",            // points 科雷点 / spools 线轴 / event 活动
      "amount": 1000,              // 数量，未知填 null
      "url": "https://accounts.klei.com/link/HappyHolidays2026",
      "note": "",
      "source": "Steam 官方公告",
      "discoveredAt": "2026-12-17",
      "deadlineDate": null,        // 截止日 YYYY-MM-DD，无则 null
      "claimed": true,             // 默认种子状态；浏览器本地状态优先
      "claimedAt": "2026-12-24T15:00:13+08:00",
      "expired": false
    }
  ]
}
```

手动改数据：直接编辑这个文件提交即可。注意 `code` 必须唯一，
`url` 只允许 `https://*.klei.com`（前端白名单，防钓鱼链接）。

## 自动检查脚本

- `scripts/check_rewards.py`：纯 Python 标准库，无需装任何依赖。
  来源：Klei 官方论坛、Steam 新闻 API（DST appid 322330）、Reddit r/dontstarve。
  额外来源加到 `data/sources.json`（格式见文件内示例）。
- 规则：只认 `accounts.klei.com/link/<code>`，code 严格校验、去重，
  只追加新条目；任何来源失败只跳过，脚本永不报错退出；
  没新链接就不改文件（不会产生空提交）。
- 本地试跑：`python3 scripts/check_rewards.py --dry-run`（只报告不写文件）。
- 测试：`python3 -m unittest discover -s tests -v`。

## 目录结构

```
index.html                  单页网站（样式+逻辑全在里面，详细注释）
assets/                     官方科雷币/线轴图标、Titan One 字体
data/rewards.json           奖励数据（种子 + 脚本追加）
data/sources.json           自定义抓取来源（可选）
scripts/check_rewards.py    每日检查脚本
.github/workflows/check.yml GitHub Actions 定时任务
tests/                      单元测试
```

## 安全说明

- 页面所有文本渲染前转义，链接只放行 https + klei.com 域名。
- 本站不收集任何数据，没有统计、没有第三方脚本；状态只存你浏览器本地。
- 「去领取」直达 Klei 官方页，本站不经手你的 Klei 账号。

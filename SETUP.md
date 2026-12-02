# 主页配置与维护

## 发布

GitHub 个人主页 README 必须放在与你的用户名同名的 **公开仓库 `HublotCheung/HublotCheung`** 的默认分支根目录。

将本目录完整发布到该仓库的 `main` 分支，包括隐藏目录 `.github`。不需要启用 GitHub Pages。

首次推送会触发 `Update profile` 工作流。也可以在仓库的 **Actions → Update profile → Run workflow** 手动运行。完成后访问 <https://github.com/HublotCheung>。

## 自动更新

- 每天北京时间 21:23 更新（GitHub 定时任务可能延迟）。
- 七天贡献和三十天趋势：读取 GitHub 公开贡献日历；包括提交、PR、Issue 等 GitHub 认可的贡献，不是纯提交次数。日期使用 GitHub 日历的 UTC 边界，包含尚未结束的当天。
- 语言分布：GitHub API 返回的公开、非 Fork、未归档项目的主要语言，按仓库数量计数。排除同名主页仓库和未识别语言的仓库。不是代码字节数，也不是编程时间。
- 仓库数量是当前总量，不是七天内新增数量。
- 贪吃蛇：`Platane/snk` 根据本人贡献生成，支持深浅色。首次成功生成后显示；失败时保留旧图，其余统计继续更新。
- 浏览量使用 Komarev 第三方计数，受图片缓存影响，不是独立访客数或历史总访问量。
- GitHub 图表使用自动提供的 `GITHUB_TOKEN`，无需 GitHub 个人访问令牌；WakaTime 统计另使用下文的 OAuth Secret。不会读取私有仓库内容。

如推送步骤出现权限错误，在 **Settings → Actions → General → Workflow permissions** 检查是否允许读写。组织策略或分支保护也可能限制机器人推送。

GitHub 可能在公开仓库连续 60 天没有活动时停用定时工作流；可到 Actions 页面重新启用。

## 编辑自我介绍

介绍、项目列表和标题可以直接修改。GitHub 统计只替换两条 `PROFILE` 标记之间的内容；WakaTime 只替换两条 `WAKATIME` 标记之间的内容。保留标记即可。

## 本地更新

需要 Python 3.10+；脚本只使用标准库：

```bash
python3 scripts/update_profile.py
```

GitHub API 未登录时有较低的访问限额。若当前网络无法访问 API，脚本会报错并保留现有内容，不会用零值覆盖真实数据。CI 使用自动令牌访问 API。

## WakaTime 接入

TRAE 已安装官方扩展 `WakaTime.vscode-wakatime`。它从启用后记录编辑器活动，不能追溯安装前的编程时长。

1. 在 <https://wakatime.com> 注册或登录，打开 <https://wakatime.com/api-key>。
2. 在 TRAE 按 `⌘⇧P`，运行 `WakaTime: Api Key`，将密钥填入。也可在本机 `~/.wakatime.cfg` 的 `[settings]` 下配置 `api_key`。
3. 打开 <https://wakatime.com/oauth>，复制个人 OAuth Token。它与编辑器 API Key 不同：WakaTime 当前将 API Key 限定为插件使用，读取账户统计需要 OAuth Token。
4. 打开仓库的 [Actions Secrets](https://github.com/HublotCheung/HublotCheung/settings/secrets/actions/new)，新建名为 **`WAKATIME_TOKEN`** 的 Repository Secret，值填入 OAuth Token。
5. 在编辑器中正常打开、编辑自己的代码，再检查 [WakaTime Dashboard](https://wakatime.com/dashboard) 是否出现真实活动。
6. 到 [Update profile](https://github.com/HublotCheung/HublotCheung/actions/workflows/update-profile.yml) 手动运行一次。此后随每天的工作流自动同步。

编辑器 API Key 只保存于本机插件配置；OAuth Token 只保存于 GitHub 加密 Secret。不要把二者写入 README、项目文件或聊天，也不要将 OAuth Token 填入编辑器的 API Key 设置。

公开主页仅输出总时长、日均和语言用时，不输出项目名称、路径、机器名称或原始 API 响应。时长包含 WakaTime 的 Other 类别。

统计范围使用 WakaTime 返回的 `last_7_days` 和账户时区，通常不含今天。刚启用后即使 Dashboard 已有今日活动，这里也可能仍为空，下一统计周期会纳入。WakaTime 活动记录不是电脑开机时长，也不是提交量。

密钥缺失时保留原区块；API 计算中、限流或认证失败时保留上次内容和原同步时间，不以零值替换。可在 Actions 日志中查看提示。

## 内容依据

自我介绍与项目描述依据以下公开页面，核对日期：2026-12-02。

- <https://github.com/HublotCheung>
- <https://github.com/HublotCheung/steel-frontier>
- <https://github.com/HublotCheung/agile-sofl-toolchain>

布局恢复为接近 [JaredYe04](https://github.com/JaredYe04) 的左对齐、纵向分区风格：简短介绍、项目列表、编程统计、语言分布、浏览量、贡献趋势和贪吃蛇动画。统计默认展开；自我介绍保留初学者、谦逊交流的主题，不展示地点、公司或学校。两个更新脚本均使用这一布局。

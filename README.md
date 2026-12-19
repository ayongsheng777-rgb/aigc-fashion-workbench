# AIGC 服饰电商视觉工作台 · 多参考图真锁款 + 离线白模姿态数据库 + 局域网双模 MCP

> **核心架构**：
> 1. **8 槽位真传原图锁款**：把模特面部、基准站姿、4 件主推服饰（夹克 / T恤 / 牛仔裤 / 靴子）、眼镜配饰与影棚背景**原文件**按角色编号随请求直传生图模型（上传自动裁除手机截屏黑边）；
> 2. **完整本地化素体白模 & 3D Depth 姿态数据库（104 组全内置，零外网依赖）**：不再需要手动导入姿势图！仓库内已完整集成安全过滤后的 **104 组电商姿态**（含 98 组标准白模 5 机位 + 6 组自定义背面 `CB01–CB06`，配套全部缩略图、高清白模图与 3D Depth 深度图），默认挂载 **《外贸电商姿势组》**，支持自选序列另存为**一键套用姿势组合**与分层随机抽取；
> 3. **局域网 Streamable HTTP / SSE + 本机 stdio 双模 MCP Server（支持“智能体自身模型免 Key 接力生图”）**：
>    - 若工作台配置了火山 Seedream / 阿里 Qwen-Image / Google Gemini Image 的 API Key，则由工作台后台并发调云端 API 出图；
>    - **若工作台未配置任何云端 API Key**：自动启用内置 **`agent_self`（MCP 智能体自身生图模型）** 接力模式！接入 MCP 的智能体（如 Antigravity / Claude / Cursor 等自带生图模型的助手）通过 `shot_prepare_for_agent` 领取局域网参考图原文件与单姿态隔离提示词，用智能体自身模型出图后调 `shot_submit_from_agent(image_base64=...)` 回传工作台完成自动质检、WebP 归档、网页画册实时展示与 ZIP 打包导出！

---

## 一、快速启动（支持 Windows / macOS / 局域网访问）

默认监听 `0.0.0.0:8765`，本机与同一局域网设备均可访问网页工作台与 MCP 服务（内置预编译前端 `frontend/dist` 与完整离线白模数据库 `backend/pose_db`，开箱即用）：

- **Windows 一键启动**：双击 `start_windows.bat`
  - 首次开放局域网访问，可在管理员终端执行一次防火墙放行：
    ```bat
    netsh advfirewall firewall add rule name="AIGC-Fashion-Workbench-LAN" dir=in action=allow protocol=TCP localport=8765
    ```
  - 打包 Windows 免安装便携版 EXE：运行 `scripts\build_windows_portable.bat`（自动打包前端与完整白模库）。
- **macOS / Linux 一键启动**：
  ```bash
  ./start_mac_linux.sh
  ```

---

## 二、常用 MCP 智能体操作指令（包括“单独生成全身组 (4)”）

所有 16 个 MCP 工具不传 `project_id` 时**自动定位当前网页正在操作的活跃项目**：

### 1. 单独生成全身组 (4 张) 的 MCP 指令
- **直接发给智能体的自然语言指令**：
  > `帮我按当前项目选定的白模姿态，单独生成全身组（调用 batch_start 设 groups=["fullbody"]，共 4 张全身成图；若定妆基准图未生成则自动先出定妆锚点），跑完把全身组 4 张的质检结果和局域网预览链接发给我。`
- **单独生成全身组 (4 张) 并直接打包导出 ZIP**：
  > `帮我单独生成当前项目的全身组 4 张成图（batch_start 传 groups=["fullbody"], wait_for_completion=True），生成完成后调用 export_pack(group_key="fullbody") 单独打包全身组 ZIP 发我局域网下载链接。`
- **对应的底层 MCP 工具标准参数**：
  ```json
  {
    "tool": "batch_start",
    "arguments": {
      "groups": ["fullbody"],
      "wait_for_completion": true
    }
  }
  ```

### 2. 其它高频自然语言 MCP 指令
- **体检 + 3+1 先验**：`我已经把 8 个槽位素材上传好了，帮我体检一下并确认当前《外贸电商姿势组》，没问题就先跑 3+1 先验，跑完把质检结果发给我。`
- **白模换姿 / 新增一键套用组合**：`在白模姿态库的电商主推站姿里帮我挑选 4 个不同机位角度的姿态应用到项目，并另存为一键套用姿势组合“秋冬画册站姿组”。`
- **肢体简化安全重做**：`fullbody-02 的手部姿势有点别扭，帮我对 fullbody-02 执行“肢体简化安全重做”（simplified_limbs=True），保留原图方便我对比。`

---

## 三、局域网 MCP 接入配置示例

打开工作台右上角 **【✦ 局域网 MCP】** 可一键复制带真实局域网 IP 与 Token 的配置 JSON：

```json
{
  "mcpServers": {
    "aigc-fashion-workbench": {
      "type": "streamable-http",
      "url": "http://<工作台局域网IP>:8765/mcp",
      "headers": {
        "Authorization": "Bearer <你的MCP令牌>"
      }
    }
  }
}
```
> 不支持自定义 Header 的客户端可直接填免 Header 地址：`http://<工作台局域网IP>:8765/mcp?token=<你的MCP令牌>`

---

## 四、内置完整白模姿态数据库说明与署名

- 本地离线数据库路径：`backend/pose_db/`（含 `pose-zh.json` 索引、490 组多机位素体白模缩略图与高清图、490 组 Depth 深度缩略图与高清图）及 `backend/presets/custom_back/`（6 组自定义背面白模与 3D Z-Buffer Depth 深度图）。
- 开源姿态数据署名：源自 [`ai-pose-gallery-zh`](https://github.com/anhao/ai-pose-gallery-zh)（展示站 <https://ai-pose-gallery.pages.dev/>），原作者 **ギア (@giaaibusi)**，中文整理维护者 **anhao**。本项目经服务端安全过滤仅保留 98 组常规电商单人姿态（剔除性感/双人类别）并补充 6 组自定义背面姿态，严禁将白模数据集单独拆出转售。

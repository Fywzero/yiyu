# 一隅 (Yiyu)

> 在嘈杂推荐算法与无脑短视频轰炸之外，留给主动关注与深度思考的一块清静角落。

**一隅 (Yiyu)** 是一套面向私域关注视频流（如微信视频号订阅）的**纯净阅读界面 + 双入口 AI 深度拆解与选品情报总线**。它旨在解决三个长期割裂的工程痛点：

1. **拒绝算法投喂与 7 天掉签**：提供「晨光雾白 / 柔和夜色」双主题响应式 Web / PWA 客户端（[web/feed.html](web/feed.html)），仅按纯粹时间线呈现你主动关注的频道动态，适配桌面双栏影院模式与 iOS 主屏幕全屏 9:16 竖屏自适应播放，无需维护每 7 天失效的侧载安装包。
2. **唯一常驻微信底座（告别掉线与顶号）**：淘汰易受风控掉线且与电脑端互顶的容器版微信，统一复用 KVM 虚拟机内唯一常驻的 Windows 微信实例，通过动态 UIA 自愈（[win11/ensure_channels.py](win11/ensure_channels.py)）与纯 Unix Domain Socket 桥接（[src/yiyu/bridge.py](src/yiyu/bridge.py)）同时支撑在线流式解密播放、群聊监控与单条链接抓取。
3. **双入口归一 AI 拆解与选品情报仓**：无论从**手机微信机器人（Hermes）**还是**远程决策智能体（Muse）**丢入视频链接，底层均收拢至同一条本地 Linux 流水线（[src/yiyu/pipeline.py](src/yiyu/pipeline.py)）完成抓取解密、本地离线 `faster-whisper` 语音转写、关键帧抽取、经验靠谱度三栏核验，以及 **TB / XY / PDD / JD 全渠道选品情报包**前置采集。

---

## 一、系统架构

```mermaid
flowchart TD
    subgraph ViewClients["纯净观看端 (零算法 · 免重签)"]
        WEB["一隅 Web / iOS 主屏幕 PWA / macOS 桌面端"]
    end

    subgraph AgentEntries["AI 交互与决策双入口"]
        E1["入口 1: 手机微信机器人 (Hermes)"]
        E2["入口 2 & 选品决策: Muse (专属购物选品对话)"]
    end

    subgraph LinuxCore["Linux 本地算力与统一执行总线"]
        BRIDGE["Unix Socket 桥: yiyu-bridge (wx2022.sock, 零代理端口暴露)"]
        PIPE["统一拆解流水线: yiyu-pipeline"]
        ASR["本地 CPU 离线转写: faster-whisper (HF_HUB_OFFLINE=1)"]
        INTEL["多模态核验层: Vision 关键帧识型号 + 联网核查口碑/行情"]
        DOSSIER["选品情报仓: ~/video-archive/sourcing/latest_sourcing.md"]
        GC["临时媒体池: 音轨阅后即删 / 原片 72h & 10GB 滚动回收"]
    end

    subgraph Win11Base["Windows KVM 虚拟机 (唯一常驻微信登录态)"]
        WX["Weixin.exe (唯一登录实例，零顶号)"]
        WXDL["视频号流解密服务 (:2022 ISAAC64 + SunnyNet CA)"]
        UIA["动态 UIA 保活与休眠 (ensure_channels / close_channels)"]
    end

    WEB -->|"HTTPS 同源流请求"| BRIDGE
    BRIDGE -->|"本机回环隧道 127.0.0.1"| WXDL

    E1 --> PIPE
    E2 -->|"内网 SSH 远程触发 (0 视频/图片流量消耗)"| PIPE

    PIPE -->|"视频号适配器 (MD5 双端校验 + VM 零残留清理)"| WXDL
    WXDL -.-> WX
    UIA -.-> WX

    PIPE --> ASR --> INTEL
    INTEL --> GC
    INTEL -->|"结构化参数 / 各平台行情 / 竞品与翻车点"| DOSSIER --> E2
    INTEL -->|"文字稿 + 经验真伪三栏结论"| E1
```

---

## 二、目录结构

```text
yiyu/
├── pyproject.toml                         # uv 标准项目与 CLI 入口声明
├── .env.example                           # 环境变量配置模板（无硬编码密钥或地址）
├── src/yiyu/
│   ├── adapters.py                        # 视频源适配器协议与默认微信视频号实现
│   ├── pipeline.py                        # 统一抓取、离线 Whisper 转写、抽帧与 TTL 回收 CLI
│   └── bridge.py                          # 纯 Unix Socket 流桥接、按需唤醒与元数据内存缓存
├── web/
│   └── feed.html                          # 「一隅」单文件响应式前端（纯矢量 SVG / 日夜双主题）
├── win11/
│   ├── ensure_channels.py                 # Windows 微信 4.2+ 动态 UIA 视频号连接自愈脚本
│   └── close_channels.py                  # 闲置关闭视频号自动播放子窗口（防后台耗电发热）
├── skills/yiyu-video-workflow/
│   └── SKILL.md                           # 双入口 Agent 技能规约（文字稿 / 选品仓 / 真伪核验）
└── tests/
    └── test_adapters.py                   # 路由隔离、无端口扩展协议与缓存回收单元测试
```

---

## 三、纯净网络边界与第三方视频源扩展建议（重要）

### 1. 零外部代理端口暴露原则
为了保持架构绝对纯粹、合规与最小攻击面：
* **默认仅聚焦私域关注视频流**：内置仅启用 `WeChatChannelsAdapter`，前端与后端均**不包含** YouTube 等外网公共平台搜索框或嵌入式播放器。
* **不留出任何代理端口**：容器与宿主机之间仅通过受权限管控的本地文件系统 **Unix Domain Socket**（`wx2022.sock`，权限 `0660`）通信；不开启、不映射也不预留任何 HTTP/SOCKS 外部代理端口。

### 2. 如何自行扩展适配其他视频源（进程内协议，不留端口）
如果你需要在自己的本地环境中适配其他合规视频源（例如：团队内网培训视频库、公开课 RSS、Bilibili 专栏或本地 NAS 归档源），**请勿通过暴露代理端口的方式绕行**，建议直接在进程内实现 [`VideoSourceAdapter`](src/yiyu/adapters.py) 协议并注册：

```python
from pathlib import Path
from yiyu.adapters import MediaArtifact, register_adapter


class CustomCourseAdapter:
    """示例：在进程内适配自有视频源，不暴露任何额外网络端口。"""

    name = "custom_course"

    def can_handle(self, url: str) -> bool:
        return url.startswith("https://courses.example.org/video/")

    def fetch_media(self, url: str, task_dir: Path, slug: str) -> MediaArtifact:
        target_mp4 = task_dir / "00_source" / "video.mp4"
        # 在进程内完成合规拉取并写入 target_mp4 ...
        return MediaArtifact(
            platform=self.name,
            title="示例课程标题",
            author="讲师名",
            description="课程简介",
            video_path=target_mp4,
        )


# 注册后即可直接复用下游全部 faster-whisper 离线转写、关键帧识图与选品情报打包链路
register_adapter(CustomCourseAdapter())
```

---

## 四、空间与功耗治理机制

* **虚拟机侧严格零残留**：视频号加密流在 Windows 虚拟机内完成 `ISAAC64` 头解密与 `ftyp/moov/mdat` 盒子校验并拉回 Linux 核对 MD5 后，`finally` 块当场销毁虚拟机内全部 `.enc.mp4`、`.mp4` 与临时 JSON，防止虚拟磁盘膨胀。
* **音视频阅后即焚，仅永久留存文本结晶**：
  * 中间 `16kHz` `.wav` 音轨在 `faster-whisper` 转写完成的下一秒立即删除；
  * 原始 `.mp4` 与关键帧缓存默认执行 **72 小时 TTL + 10 GB 容量硬上限**自动滚动淘汰；
  * 永久保留的仅为纯文本 Markdown（带时间戳文字稿、设备选品情报包、真伪核验结论），单篇仅 `15~30 KB`。
* **脉冲式按需运行（低温待机）**：`yiyu-pipeline` 与离线语音转写均为一次性按需进程，无任务时 CPU 与内存占用为 `0`。

---

## 五、快速开始

### 1. 环境初始化（基于 `uv`）
```bash
git clone git@github.com:Fywzero/yiyu.git ~/Developer/yiyu
cd ~/Developer/yiyu

uv sync --extra dev
cp .env.example .env
```

### 2. 运行单元测试
```bash
uv run pytest
```

### 3. 执行单条视频离线转写与抽帧拆解
```bash
# 确保本地已缓存 Systran/faster-whisper-base 模型，全程离线转写
uv run yiyu-pipeline --url "https://weixin.qq.com/sph/<短码>"
```

### 4. 启动 Unix Socket 流桥接与前端
1. 在宿主机运行 `uv run yiyu-bridge` 生成本地 `wx2022.sock`；
2. 将 `web/feed.html` 挂载至你的静态服务路径（如 `/static/feed.html`）；
3. 桌面端可通过独立无边框窗口模式打开，iOS 端使用 Safari 打开后点击「分享 → 添加到主屏幕」，即可获得名为 **「一隅」** 的原生全屏关注流应用。

---

## License

MIT License

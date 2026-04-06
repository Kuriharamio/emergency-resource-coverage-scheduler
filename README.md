# 城市应急资源分布分析与调度系统（未来灾害调控微科研）

本项目面向未来灾害调控微科研场景，使用 Python 3.10 从零实现：

1. 应急资源数据采集（高德 API 为主，政府官网补充）
2. 资源覆盖分析与空白区识别（500m×500m 网格法）
3. 交互式地图展示（资源点、覆盖圈、空白区）
4. 简单应急调度模型（Dijkstra 最短路径思路）

## 项目目录结构（已按文件夹整理）

```text
crawler/
├─ README.md
├─ requirements.txt
├─ src/                                    # 核心代码
│  ├─ __init__.py
│  ├─ emergency_resource_crawler.py        # 模块2：应急资源爬虫
│  ├─ coverage_analysis.py                 # 模块3：覆盖分析与空白区识别
│  ├─ map_visualization.py                 # 模块4：交互式地图可视化
│  └─ resource_scheduling.py               # 模块5：应急资源调度模型
├─ scripts/                                # 演示脚本
│  └─ run_demo_shenzhen_longgang.py
├─ docs/                                   # 文档模板
│  ├─ micro_research_report_template.md
│  └─ faq_troubleshooting.md
└─ output/                                 # 运行后自动生成
   ├─ checkpoints/
   ├─ logs/
   ├─ maps/
   └─ reports/
```

## 环境准备（Conda）

### 1）创建 Python 3.10 环境

```bash
conda create -n emergency_py310 python=3.10 -y
```

### 2）激活环境

```bash
conda activate emergency_py310
```

### 3）安装依赖

```bash
pip install -r requirements.txt
```

## 配置高德 Key（环境变量）

### Linux / macOS（当前终端临时生效）

```bash
export AMAP_KEY="你的高德Key"
```

### Linux / macOS（长期生效，推荐）

```bash
echo 'export AMAP_KEY="你的高德Key"' >> ~/.bashrc
source ~/.bashrc
```

### Windows PowerShell

```powershell
setx AMAP_KEY "你的高德Key"
```

验证环境变量：

```bash
echo $AMAP_KEY
```

## 运行顺序（推荐）

### 1）先抓取数据

```bash
python src/emergency_resource_crawler.py --city 深圳市 --district 南山区 --amap-key $AMAP_KEY
```

### 2）再做覆盖分析

```bash
python src/coverage_analysis.py --city 深圳市 --district 南山区
```

### 3）生成交互式地图

```bash
python src/map_visualization.py --city 深圳市 --district 南山区
```

### 4）运行应急调度示例

```bash
python src/resource_scheduling.py --city 深圳市 --district 南山区 --resource-type 医院 --quantity 2 --disaster-lat 22.7200 --disaster-lon 114.2478
```

### 5）完整串联演示

```bash
python scripts/run_demo_shenzhen_longgang.py --amap-key $AMAP_KEY
```

## 数据合规提醒

- 本项目严格用于教学与科研学习，不用于商业用途。
- 高德地图 API 调用请遵守官方服务条款与配额限制。
- 若采集政府官网公开数据，请保留来源信息，避免高频请求。

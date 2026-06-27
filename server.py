#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
FEFLOW MCP 服务器
通过 MCP 协议使 AI 助手能够操控 FEFLOW 地下水模拟软件。
使用 Python 3.9 子进程桥接 FEFLOW IFM API。
"""

import os
import sys
import json
import logging
from pathlib import Path
from mcp.server.models import InitializationOptions
import mcp.types as types
from mcp.server import NotificationOptions, Server
import mcp.server.stdio
from pydantic import AnyUrl
from typing import Any, Dict, List

sys.dont_write_bytecode = True

from feflow_controller import FEFLOWController

# ============ 配置 Windows UTF-8 编码 ============
if sys.platform == "win32" and os.environ.get('PYTHONIOENCODING') is None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# ============ 日志配置 ============
log_dir = os.path.dirname(__file__)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(log_dir, 'feflow_mcp.log'), encoding='utf-8')
    ]
)

logger = logging.getLogger('mcp_feflow_server')
logger.info("启动 FEFLOW MCP 服务器")

# ============ Prompt 模板 ============
PROMPT_TEMPLATE = """
助手的目标是帮助用户操控 FEFLOW 地下水模拟软件。通过这个 MCP 服务，您可以直接在对话中进行以下操作：

<feflow-mcp>

**FEFLOW MCP 服务器功能概述：**

此服务器提供了与 FEFLOW 地下水模型的完整交互能力：

### 文档管理
- `load_document`: 加载 FEFLOW 模型文件（.fem 或 .dac）
- `save_document`: 保存当前模型
- `close_document`: 关闭当前模型
- `get_model_info`: 获取模型的基本信息（节点数、单元数、问题类型等）

### 网格操作
- `get_number_of_nodes`: 获取模型节点总数
- `get_number_of_elements`: 获取模型单元总数
- `get_node_coordinates`: 获取节点坐标（支持单个或批量）
- `get_element_nodes`: 获取单元节点连接关系
- `get_mesh_stats`: 获取网格统计信息（包括包围盒）

### 参数管理
- `list_parameters`: 列出所有可用的参数类型（水头、渗透系数等）
- `get_param_values`: 读取指定参数的值（含统计信息）
- `set_param_values`: 设置指定参数的值

### 模拟结果
- `get_results`: 获取指定时间步的模拟结果
- `get_time_steps_info`: 获取时间步信息列表

### 材料属性
- `get_material_properties`: 获取材料属性（渗透系数、储水系数、孔隙度等）

### 数据导出
- `export_results_csv`: 将模拟结果导出为 CSV 文件
- `export_results_shapefile`: 将网格数据导出为 GIS 格式（CSV）

### 系统信息
- `get_kernel_info`: 获取 FEFLOW 内核版本和配置信息

</feflow-mcp>

请以友好的方式开始演示，例如："您好！我已连接到 FEFLOW MCP 服务器，可以帮助您分析和处理地下水模型。您可以让我加载模型、查看参数、导出结果等。请问您需要什么帮助？"
"""


class Config:
    """配置管理"""

    def __init__(self):
        config_path = os.path.join(os.path.dirname(__file__), 'config.json')
        with open(config_path, 'r', encoding='utf-8') as f:
            self.config = json.load(f)
        logger.info("配置文件加载成功")

    @property
    def server_name(self) -> str:
        return self.config['server']['name']

    @property
    def server_version(self) -> str:
        return self.config['server']['version']

    @property
    def feflow_config(self) -> dict:
        return self.config.get('feflow', {})

    @property
    def output_config(self) -> dict:
        return self.config.get('output', {})


class FEFLOWService:
    """FEFLOW 业务服务层 - 封装所有 FEFLOW 操作"""

    def __init__(self, config: Config):
        self.config = config
        self.controller = FEFLOWController(config.config)
        self.model_state = {
            "document_loaded": False,
            "document_path": "",
            "document_type": "",
            "last_command": "",
            "last_result": ""
        }
        logger.info("FEFLOW 服务已初始化")

    def start(self) -> bool:
        """启动 FEFLOW 桥接服务"""
        return self.controller.start()

    def stop(self):
        """停止 FEFLOW 桥接服务"""
        self.controller.stop()

    def _update_state(self, result: dict, command: str):
        """更新服务状态"""
        self.model_state["last_command"] = command
        if result.get('success'):
            self.model_state["last_result"] = "成功"
            if 'path' in result:
                self.model_state["document_path"] = result['path']
            if 'type' in result:
                self.model_state["document_type"] = result['type']
        else:
            error_msg = result.get('error', {}).get('message', '未知错误')
            self.model_state["last_result"] = f"失败: {error_msg}"

    # ============ 文档管理 ============

    def load_document(self, path: str) -> str:
        result = self.controller.load_document(path)
        self._update_state(result, f"加载文档: {path}")
        if result.get('success'):
            self.model_state["document_loaded"] = True
        return self._format_result(result)

    def save_document(self, path: str = None) -> str:
        result = self.controller.save_document(path)
        self._update_state(result, f"保存文档: {path or '当前路径'}")
        return self._format_result(result)

    def close_document(self) -> str:
        result = self.controller.close_document()
        self.model_state["document_loaded"] = False
        self.model_state["document_path"] = ""
        self._update_state(result, "关闭文档")
        return self._format_result(result)

    def get_model_info(self) -> str:
        result = self.controller.get_model_info()
        self._update_state(result, "获取模型信息")
        return self._format_result(result)

    # ============ 网格操作 ============

    def get_number_of_nodes(self) -> str:
        result = self.controller.get_number_of_nodes()
        self._update_state(result, "获取节点数")
        return self._format_result(result)

    def get_number_of_elements(self) -> str:
        result = self.controller.get_number_of_elements()
        self._update_state(result, "获取单元数")
        return self._format_result(result)

    def get_node_coordinates(self, node_index: int = None,
                             start_index: int = None,
                             end_index: int = None) -> str:
        result = self.controller.get_node_coordinates(node_index, start_index, end_index)
        self._update_state(result, "获取节点坐标")
        return self._format_result(result)

    def get_element_nodes(self, element_index: int = None,
                          start_index: int = None,
                          end_index: int = None) -> str:
        result = self.controller.get_element_nodes(element_index, start_index, end_index)
        self._update_state(result, "获取单元节点")
        return self._format_result(result)

    def get_mesh_stats(self) -> str:
        result = self.controller.get_mesh_stats()
        self._update_state(result, "获取网格统计")
        return self._format_result(result)

    # ============ 参数管理 ============

    def list_parameters(self) -> str:
        result = self.controller.list_parameters()
        self._update_state(result, "列出参数")
        return self._format_result(result)

    def get_param_values(self, param_name: str) -> str:
        result = self.controller.get_param_values(param_name)
        self._update_state(result, f"获取参数: {param_name}")
        return self._format_result(result)

    def set_param_values(self, param_name: str, values: list) -> str:
        result = self.controller.set_param_values(param_name, values)
        self._update_state(result, f"设置参数: {param_name}")
        return self._format_result(result)

    # ============ 结果数据 ============

    def get_results(self, param_name: str = "P_HEAD", time_step: int = -1) -> str:
        result = self.controller.get_results(param_name, time_step)
        self._update_state(result, f"获取结果: {param_name}")
        return self._format_result(result)

    def get_time_steps_info(self) -> str:
        result = self.controller.get_time_steps_info()
        self._update_state(result, "获取时间步信息")
        return self._format_result(result)

    # ============ 材料属性 ============

    def get_material_properties(self) -> str:
        result = self.controller.get_material_properties()
        self._update_state(result, "获取材料属性")
        return self._format_result(result)

    # ============ 数据导出 ============

    def export_results_csv(self, output_path: str, param_names: list = None,
                           time_step: int = -1) -> str:
        result = self.controller.export_results_csv(output_path, param_names, time_step)
        self._update_state(result, f"导出结果: {output_path}")
        return self._format_result(result)

    def export_results_shapefile(self, output_dir: str) -> str:
        result = self.controller.export_results_shapefile(output_dir)
        self._update_state(result, f"导出shapefile: {output_dir}")
        return self._format_result(result)

    # ============ 系统信息 ============

    def get_kernel_info(self) -> str:
        result = self.controller.get_kernel_info()
        self._update_state(result, "获取内核信息")
        return self._format_result(result)

    # ============ 辅助方法 ============

    def _format_result(self, result: dict) -> str:
        """格式化结果为可读字符串"""
        if result.get('success'):
            # 移除 success 字段，展示其他内容
            display = {k: v for k, v in result.items() if k != 'success'}
            return json.dumps(display, ensure_ascii=False, indent=2)
        else:
            error = result.get('error', {})
            return f"错误 [{error.get('code', 'UNKNOWN')}]: {error.get('message', '未知错误')}"


async def main():
    """MCP 服务器主函数"""
    config = Config()
    feflow_service = FEFLOWService(config)

    # 启动 FEFLOW 桥接
    if not feflow_service.start():
        logger.error("无法启动 FEFLOW 桥接服务，MCP 服务器将以降级模式运行")
        # 继续运行，但 FEFLOW 操作可能不可用

    server = Server("feflow-mcp-server")

    # ============ 资源 ============

    @server.list_resources()
    async def handle_list_resources() -> list[types.Resource]:
        return [
            types.Resource(
                uri=AnyUrl("feflow://model/state"),
                name="FEFLOW 模型状态",
                description="当前加载的 FEFLOW 模型状态信息",
                mimeType="application/json",
            )
        ]

    @server.read_resource()
    async def handle_read_resource(uri: AnyUrl) -> str:
        if str(uri) == "feflow://model/state":
            return json.dumps(feflow_service.model_state, ensure_ascii=False, indent=2)
        raise ValueError(f"未知资源: {uri}")

    # ============ 工具定义 ============

    @server.list_tools()
    async def handle_list_tools() -> list[types.Tool]:
        return [
            # ---- 文档管理 ----
            types.Tool(
                name="load_document",
                description="加载 FEFLOW 模型文件（支持 .fem 和 .dac 格式）",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "FEFLOW 模型文件的完整路径"
                        }
                    },
                    "required": ["path"]
                }
            ),
            types.Tool(
                name="save_document",
                description="保存当前 FEFLOW 模型到指定路径",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "保存路径（可选，默认保存到原路径）"
                        }
                    },
                    "required": []
                }
            ),
            types.Tool(
                name="close_document",
                description="关闭当前加载的 FEFLOW 模型",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            types.Tool(
                name="get_model_info",
                description="获取当前 FEFLOW 模型的综合信息（节点数、单元数、问题类型、维度等）",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),

            # ---- 网格操作 ----
            types.Tool(
                name="get_number_of_nodes",
                description="获取 FEFLOW 模型的节点总数",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            types.Tool(
                name="get_number_of_elements",
                description="获取 FEFLOW 模型的单元总数",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            types.Tool(
                name="get_node_coordinates",
                description="获取 FEFLOW 模型节点坐标。可获取单个节点或批量获取指定范围的节点坐标（X, Y, Z）",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "node_index": {
                            "type": "integer",
                            "description": "节点索引（可选，指定则获取单个节点）"
                        },
                        "start_index": {
                            "type": "integer",
                            "description": "起始节点索引（批量获取时使用）"
                        },
                        "end_index": {
                            "type": "integer",
                            "description": "结束节点索引（批量获取时使用，不包含）"
                        }
                    },
                    "required": []
                }
            ),
            types.Tool(
                name="get_element_nodes",
                description="获取 FEFLOW 模型单元节点连接关系。可获取单个单元或批量获取",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "element_index": {
                            "type": "integer",
                            "description": "单元索引（可选，指定则获取单个单元）"
                        },
                        "start_index": {
                            "type": "integer",
                            "description": "起始单元索引（批量获取时使用）"
                        },
                        "end_index": {
                            "type": "integer",
                            "description": "结束单元索引（批量获取时使用，不包含）"
                        }
                    },
                    "required": []
                }
            ),
            types.Tool(
                name="get_mesh_stats",
                description="获取网格统计信息，包括节点/单元数量和包围盒范围",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),

            # ---- 参数管理 ----
            types.Tool(
                name="list_parameters",
                description="列出 FEFLOW 中所有可用的参数类型（如 P_HEAD 水头、P_CONDUCT 渗透系数等）",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            types.Tool(
                name="get_param_values",
                description="读取 FEFLOW 模型中指定参数的值，包含统计信息（最小值、最大值、平均值等）",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "param_name": {
                            "type": "string",
                            "description": "参数名称（如 P_HEAD, P_CONDUCT, P_SOUF 等，或使用 list_parameters 查看可用参数）"
                        }
                    },
                    "required": ["param_name"]
                }
            ),
            types.Tool(
                name="set_param_values",
                description="设置 FEFLOW 模型中指定参数的值",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "param_name": {
                            "type": "string",
                            "description": "参数名称（如 P_CONDUCT, P_SOUF 等）"
                        },
                        "values": {
                            "type": "array",
                            "description": "参数值数组（长度需与模型节点/单元数匹配）",
                            "items": {"type": "number"}
                        }
                    },
                    "required": ["param_name", "values"]
                }
            ),

            # ---- 材料属性 ----
            types.Tool(
                name="get_material_properties",
                description="获取 FEFLOW 模型的材料属性（渗透系数、储水系数、孔隙度、导水系数等）",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),

            # ---- 模拟结果 ----
            types.Tool(
                name="get_results",
                description="获取 FEFLOW DAC 文件的模拟结果数据。支持指定参数类型和时间步",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "param_name": {
                            "type": "string",
                            "description": "参数名称，默认 P_HEAD（水头）"
                        },
                        "time_step": {
                            "type": "integer",
                            "description": "时间步索引（默认 -1 表示最后一个时间步）"
                        }
                    },
                    "required": []
                }
            ),
            types.Tool(
                name="get_time_steps_info",
                description="获取 FEFLOW DAC 文件的时间步信息列表（时间步长、绝对时间等）",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),

            # ---- 数据导出 ----
            types.Tool(
                name="export_results_csv",
                description="将 FEFLOW 模拟结果导出为 CSV 文件",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "output_path": {
                            "type": "string",
                            "description": "输出 CSV 文件路径"
                        },
                        "param_names": {
                            "type": "array",
                            "description": "要导出的参数名称列表（如 ['P_HEAD', 'P_FLUX']）",
                            "items": {"type": "string"}
                        },
                        "time_step": {
                            "type": "integer",
                            "description": "时间步索引（默认 -1 表示最后一个时间步）"
                        }
                    },
                    "required": ["output_path"]
                }
            ),
            types.Tool(
                name="export_results_shapefile",
                description="将 FEFLOW 网格数据导出为 GIS 兼容格式（节点为点坐标 CSV，单元为连接关系 CSV）",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "output_dir": {
                            "type": "string",
                            "description": "输出目录路径"
                        }
                    },
                    "required": ["output_dir"]
                }
            ),

            # ---- 系统信息 ----
            types.Tool(
                name="get_kernel_info",
                description="获取 FEFLOW 内核版本信息、安装路径和 Python 环境信息",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
        ]

    # ============ 工具调用 ============

    @server.call_tool()
    async def handle_call_tool(
        name: str,
        arguments: dict[str, Any] | None
    ) -> list[types.TextContent]:
        logger.info(f"调用工具: {name}, 参数: {arguments}")

        try:
            if name == "load_document":
                path = arguments.get("path") if arguments else None
                if not path:
                    raise ValueError("缺少文件路径参数 'path'")
                result = feflow_service.load_document(path)
                return [types.TextContent(type="text", text=result)]

            elif name == "save_document":
                path = arguments.get("path") if arguments else None
                result = feflow_service.save_document(path)
                return [types.TextContent(type="text", text=result)]

            elif name == "close_document":
                result = feflow_service.close_document()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_model_info":
                result = feflow_service.get_model_info()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_number_of_nodes":
                result = feflow_service.get_number_of_nodes()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_number_of_elements":
                result = feflow_service.get_number_of_elements()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_node_coordinates":
                node_index = arguments.get("node_index") if arguments else None
                start_index = arguments.get("start_index") if arguments else None
                end_index = arguments.get("end_index") if arguments else None
                result = feflow_service.get_node_coordinates(node_index, start_index, end_index)
                return [types.TextContent(type="text", text=result)]

            elif name == "get_element_nodes":
                element_index = arguments.get("element_index") if arguments else None
                start_index = arguments.get("start_index") if arguments else None
                end_index = arguments.get("end_index") if arguments else None
                result = feflow_service.get_element_nodes(element_index, start_index, end_index)
                return [types.TextContent(type="text", text=result)]

            elif name == "get_mesh_stats":
                result = feflow_service.get_mesh_stats()
                return [types.TextContent(type="text", text=result)]

            elif name == "list_parameters":
                result = feflow_service.list_parameters()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_param_values":
                param_name = arguments.get("param_name") if arguments else None
                if not param_name:
                    raise ValueError("缺少参数名称 'param_name'")
                result = feflow_service.get_param_values(param_name)
                return [types.TextContent(type="text", text=result)]

            elif name == "set_param_values":
                param_name = arguments.get("param_name") if arguments else None
                values = arguments.get("values") if arguments else None
                if not param_name:
                    raise ValueError("缺少参数名称 'param_name'")
                if not values:
                    raise ValueError("缺少参数值 'values'")
                result = feflow_service.set_param_values(param_name, values)
                return [types.TextContent(type="text", text=result)]

            elif name == "get_material_properties":
                result = feflow_service.get_material_properties()
                return [types.TextContent(type="text", text=result)]

            elif name == "get_results":
                param_name = arguments.get("param_name", "P_HEAD") if arguments else "P_HEAD"
                time_step = arguments.get("time_step", -1) if arguments else -1
                result = feflow_service.get_results(param_name, time_step)
                return [types.TextContent(type="text", text=result)]

            elif name == "get_time_steps_info":
                result = feflow_service.get_time_steps_info()
                return [types.TextContent(type="text", text=result)]

            elif name == "export_results_csv":
                output_path = arguments.get("output_path") if arguments else None
                param_names = arguments.get("param_names") if arguments else None
                time_step = arguments.get("time_step", -1) if arguments else -1
                if not output_path:
                    raise ValueError("缺少输出路径 'output_path'")
                result = feflow_service.export_results_csv(output_path, param_names, time_step)
                return [types.TextContent(type="text", text=result)]

            elif name == "export_results_shapefile":
                output_dir = arguments.get("output_dir") if arguments else None
                if not output_dir:
                    raise ValueError("缺少输出目录 'output_dir'")
                result = feflow_service.export_results_shapefile(output_dir)
                return [types.TextContent(type="text", text=result)]

            elif name == "get_kernel_info":
                result = feflow_service.get_kernel_info()
                return [types.TextContent(type="text", text=result)]

            else:
                raise ValueError(f"未知工具: {name}")

        except Exception as e:
            logger.error(f"工具调用失败 [{name}]: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"错误: {str(e)}")]

    # ============ Prompt ============

    @server.list_prompts()
    async def handle_list_prompts() -> list[types.Prompt]:
        return [
            types.Prompt(
                name="feflow-assistant",
                description="FEFLOW 地下水模拟助手，帮助用户分析和操控 FEFLOW 模型",
                arguments=[],
            )
        ]

    @server.get_prompt()
    async def handle_get_prompt(
        name: str, arguments: dict[str, str] | None
    ) -> types.GetPromptResult:
        if name != "feflow-assistant":
            raise ValueError(f"未知的提示: {name}")

        return types.GetPromptResult(
            description="FEFLOW 助手提示模板",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=PROMPT_TEMPLATE.strip()),
                )
            ],
        )

    # ============ 启动服务器 ============

    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        logger.info("FEFLOW MCP 服务器正在使用 stdio 传输运行")
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name=config.server_name,
                server_version=config.server_version,
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )

    # 清理
    feflow_service.stop()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())

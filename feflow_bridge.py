#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
FEFLOW IFM 桥接服务
运行于 Python 3.9 环境，通过 stdin/stdout JSON 协议与 MCP 服务器通信。
每个命令以 JSON 行输入，结果以 JSON 行输出。
特殊命令: {"method": "__EXIT__"} 退出桥接服务。
"""

import sys
import os
import json
import traceback

# ============ FEFLOW 环境初始化 ============
# 注意: FEFLOW 的 ifm/__init__.py 使用 feflow_root+'bin64' 字符串拼接，
# 因此 FEFLOW75_ROOT 必须以路径分隔符结尾
_FEFLOW_ROOT = os.environ.get('FEFLOW75_ROOT', r'D:\专业软件')
_FEFLOW_ROOT = _FEFLOW_ROOT.rstrip('\\/') + '\\'  # 确保以反斜杠结尾
FEFLOW_ROOT = _FEFLOW_ROOT
FEFLOW_BIN = FEFLOW_ROOT + 'bin64'

os.environ['FEFLOW75_ROOT'] = FEFLOW_ROOT

if FEFLOW_BIN not in sys.path:
    sys.path.insert(0, FEFLOW_BIN)

# Windows DLL 搜索路径
if sys.platform == "win32" and hasattr(os, 'add_dll_directory'):
    try:
        os.add_dll_directory(FEFLOW_BIN)
    except Exception as e:
        print(f"[FEFLOW-BRIDGE] DLL 目录添加失败: {e}", file=sys.stderr)

# 输出流设置
if sys.platform == "win32":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def log(msg: str):
    """向 stderr 输出日志（不影响 stdout JSON 通信）"""
    print(f"[FEFLOW-BRIDGE] {msg}", file=sys.stderr, flush=True)


def send_response(data: dict):
    """发送 JSON 响应到 stdout"""
    line = json.dumps(data, ensure_ascii=False, default=str)
    sys.stdout.write(line + '\n')
    sys.stdout.flush()


def send_error(code: str, message: str):
    """发送错误响应"""
    send_response({
        "success": False,
        "error": {"code": code, "message": message}
    })


# ============ 导入 FEFLOW IFM 模块 ============
try:
    import ifm
    log(f"FEFLOW IFM 模块导入成功，内核版本: {ifm.getKernelVersion()}")
except ImportError as e:
    log(f"警告: 无法导入 FEFLOW IFM 模块: {e}")
    ifm = None
except Exception as e:
    log(f"警告: FEFLOW IFM 导入异常: {e}")
    ifm = None


# ============ IFM 常量定义 ============
# FEFLOW 参数类型常量 (基于 IFM 标准定义)
PARAM_CONSTANTS = {
    # 流动参数
    "P_HEAD": 0,        # 水头
    "P_HYDP": 1,        # 水压
    "P_FLUX": 2,        # 流量
    "P_SOUF": 3,        # 源汇项
    "P_VELX": 4,        # X方向流速
    "P_VELY": 5,        # Y方向流速
    "P_VELZ": 6,        # Z方向流速
    "P_SATU": 7,        # 饱和度
    "P_WCONT": 8,       # 含水量
    # 传输参数
    "P_CONC": 10,       # 浓度
    "P_TEMP": 11,       # 温度
    "P_DISP": 12,       # 弥散
    # 材料属性
    "P_CONDUCT": 20,    # 渗透系数
    "P_STORAT": 21,     # 储水系数
    "P_POROS": 22,      # 孔隙度
    "P_TRANS": 23,      # 导水系数
    # 边界条件
    "P_BCHEAD": 30,     # 定水头边界
    "P_BCFLUX": 31,     # 定流量边界
    "P_BCTRANS": 32,    # 传输边界
    "P_BCFLUID": 33,    # 流体通量边界
}

# 尝试从 ifm 模块获取实际常量
try:
    if ifm is not None:
        # 尝试 Enum 方式
        if hasattr(ifm, 'Enum'):
            for name in PARAM_CONSTANTS:
                if hasattr(ifm.Enum, name):
                    PARAM_CONSTANTS[name] = getattr(ifm.Enum, name)
        # 尝试直接属性方式
        for name in list(PARAM_CONSTANTS.keys()):
            if hasattr(ifm, name):
                PARAM_CONSTANTS[name] = getattr(ifm, name)
        log(f"已加载 IFM 常量: {len(PARAM_CONSTANTS)} 个")
except Exception as e:
    log(f"加载 IFM 常量时出错: {e}")


# ============ 桥接服务核心 ============

class FEFLOWBridge:
    """FEFLOW IFM 桥接服务，维护已加载的文档状态"""

    def __init__(self):
        self.doc = None
        self.doc_path = None
        self.doc_type = None  # 'fem' or 'dac'
        log("FEFLOW 桥接服务已初始化")

    def handle_command(self, cmd: dict) -> dict:
        """处理单个命令"""
        method = cmd.get('method', '')
        params = cmd.get('params', {})

        handler = getattr(self, f'_cmd_{method}', None)
        if handler is None:
            return {"success": False, "error": {"code": "UNKNOWN_METHOD", "message": f"未知方法: {method}"}}

        try:
            result = handler(params)
            if result is None:
                result = {}
            result['success'] = True
            return result
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return {"success": False, "error": {"code": "EXEC_ERROR", "message": str(e)}}

    # ============ 文档管理 ============

    def _cmd_load_document(self, params: dict) -> dict:
        """加载 FEFLOW 模型文件 (.fem 或 .dac)"""
        path = params.get('path', '')
        if not path:
            raise ValueError("缺少文件路径参数 'path'")

        if not os.path.exists(path):
            raise FileNotFoundError(f"文件不存在: {path}")

        if ifm is None:
            raise RuntimeError("FEFLOW IFM 模块未加载")

        # 关闭之前的文档
        if self.doc is not None:
            try:
                ifm.closeDocument(self.doc)
            except Exception:
                pass

        self.doc = ifm.loadDocument(path)
        self.doc_path = path
        self.doc_type = 'dac' if path.lower().endswith('.dac') else 'fem'

        return {
            "path": path,
            "type": self.doc_type,
            "message": f"已加载模型: {os.path.basename(path)}"
        }

    def _cmd_save_document(self, params: dict) -> dict:
        """保存当前模型"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        path = params.get('path', self.doc_path)
        if not path:
            raise ValueError("缺少保存路径")

        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        ifm.saveDocument(self.doc, path)
        self.doc_path = path

        return {
            "path": path,
            "message": f"模型已保存: {os.path.basename(path)}"
        }

    def _cmd_close_document(self, params: dict) -> dict:
        """关闭当前模型"""
        if self.doc is not None:
            try:
                ifm.closeDocument(self.doc)
            except Exception:
                pass
            self.doc = None
            self.doc_path = None
            self.doc_type = None

        return {"message": "文档已关闭"}

    # ============ 模型信息 ============

    def _cmd_get_model_info(self, params: dict) -> dict:
        """获取模型综合信息"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        info = {
            "path": self.doc_path,
            "type": self.doc_type,
        }

        # 获取基本信息
        doc = self.doc

        try:
            info["number_of_nodes"] = doc.getNumberOfNodes()
        except Exception as e:
            info["number_of_nodes"] = f"不可用: {e}"

        try:
            info["number_of_elements"] = doc.getNumberOfElements()
        except Exception as e:
            info["number_of_elements"] = f"不可用: {e}"

        try:
            info["number_of_time_steps"] = doc.getNumberOfTimeSteps()
        except Exception:
            info["number_of_time_steps"] = "N/A (非 DAC 文件)"

        try:
            info["problem_class"] = str(doc.getProblemClass())
        except Exception:
            info["problem_class"] = "不可用"

        try:
            info["dimension"] = doc.getDimension()
        except Exception:
            info["dimension"] = "不可用"

        # 如果 DAC 文件，获取时间信息
        if self.doc_type == 'dac':
            try:
                info["time_info"] = self._get_time_info(doc)
            except Exception as e:
                info["time_info"] = f"不可用: {e}"

        return info

    def _get_time_info(self, doc) -> dict:
        """获取 DAC 文件的时间信息"""
        time_info = {}
        n_steps = doc.getNumberOfTimeSteps()
        time_info["number_of_steps"] = n_steps

        try:
            # 获取时间步长
            time_steps = []
            for i in range(min(n_steps, 10)):
                try:
                    ts = doc.getTimeStepLength(i)
                    time_steps.append(ts)
                except Exception:
                    break
            if time_steps:
                time_info["time_step_lengths_sample"] = time_steps
        except Exception:
            pass

        return time_info

    def _cmd_get_number_of_nodes(self, params: dict) -> dict:
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")
        return {"number_of_nodes": self.doc.getNumberOfNodes()}

    def _cmd_get_number_of_elements(self, params: dict) -> dict:
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")
        return {"number_of_elements": self.doc.getNumberOfElements()}

    # ============ 网格操作 ============

    def _cmd_get_node_coordinates(self, params: dict) -> dict:
        """获取节点坐标"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        node_index = params.get('node_index')
        doc = self.doc

        if node_index is not None:
            # 获取单个节点
            try:
                x = doc.getNodeX(node_index)
                y = doc.getNodeY(node_index)
                try:
                    z = doc.getNodeZ(node_index)
                except Exception:
                    z = 0.0
                return {"node_index": node_index, "x": x, "y": y, "z": z}
            except Exception as e:
                raise RuntimeError(f"获取节点 {node_index} 坐标失败: {e}")
        else:
            # 获取所有节点
            n_nodes = doc.getNumberOfNodes()
            start = params.get('start_index', 0)
            end = params.get('end_index', n_nodes)
            start = max(0, int(start))
            end = min(n_nodes, int(end))

            nodes = []
            for i in range(start, end):
                try:
                    x = doc.getNodeX(i)
                    y = doc.getNodeY(i)
                    try:
                        z = doc.getNodeZ(i)
                    except Exception:
                        z = 0.0
                    nodes.append({"index": i, "x": x, "y": y, "z": z})
                except Exception:
                    nodes.append({"index": i, "error": "无法读取"})

            return {
                "nodes": nodes,
                "total_nodes": n_nodes,
                "range": f"{start}-{end}",
                "count": len(nodes)
            }

    def _cmd_get_element_nodes(self, params: dict) -> dict:
        """获取单元节点连接关系"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        element_index = params.get('element_index')
        doc = self.doc

        if element_index is not None:
            try:
                nodes = doc.getElementNodes(element_index)
                return {"element_index": element_index, "nodes": list(nodes)}
            except Exception as e:
                raise RuntimeError(f"获取单元 {element_index} 节点失败: {e}")
        else:
            n_elements = doc.getNumberOfElements()
            start = params.get('start_index', 0)
            end = params.get('end_index', n_elements)
            start = max(0, int(start))
            end = min(n_elements, int(end))

            elements = []
            for i in range(start, end):
                try:
                    nodes = doc.getElementNodes(i)
                    elements.append({"index": i, "nodes": list(nodes)})
                except Exception:
                    elements.append({"index": i, "error": "无法读取"})

            return {
                "elements": elements,
                "total_elements": n_elements,
                "range": f"{start}-{end}",
                "count": len(elements)
            }

    # ============ 参数管理 ============

    def _cmd_get_param_values(self, params: dict) -> dict:
        """读取模型参数值"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        param_name = params.get('param_name', '')
        if not param_name:
            raise ValueError("缺少参数名称 'param_name'")

        # 解析参数 ID
        param_id = PARAM_CONSTANTS.get(param_name.upper())
        if param_id is None:
            # 尝试直接作为整数
            try:
                param_id = int(param_name)
            except ValueError:
                raise ValueError(f"未知参数: {param_name}。可用参数: {list(PARAM_CONSTANTS.keys())}")

        doc = self.doc
        try:
            values = doc.getParamValues(param_id)
            if hasattr(values, 'tolist'):
                values = values.tolist()
            elif hasattr(values, '__iter__'):
                values = list(values)

            # 返回统计信息
            numeric_values = [v for v in values if isinstance(v, (int, float))]
            return {
                "param_name": param_name,
                "param_id": param_id,
                "total_count": len(values) if isinstance(values, list) else 1,
                "values_sample": values[:20] if isinstance(values, list) else values,
                "statistics": {
                    "min": min(numeric_values) if numeric_values else None,
                    "max": max(numeric_values) if numeric_values else None,
                    "sum": sum(numeric_values) if numeric_values else None,
                    "avg": sum(numeric_values) / len(numeric_values) if numeric_values else None,
                } if numeric_values else {}
            }
        except Exception as e:
            raise RuntimeError(f"获取参数 {param_name}(ID={param_id}) 失败: {e}")

    def _cmd_set_param_values(self, params: dict) -> dict:
        """设置模型参数值"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        param_name = params.get('param_name', '')
        values = params.get('values', [])

        if not param_name:
            raise ValueError("缺少参数名称 'param_name'")
        if not values:
            raise ValueError("缺少参数值 'values'")

        param_id = PARAM_CONSTANTS.get(param_name.upper())
        if param_id is None:
            try:
                param_id = int(param_name)
            except ValueError:
                raise ValueError(f"未知参数: {param_name}。可用参数: {list(PARAM_CONSTANTS.keys())}")

        doc = self.doc
        try:
            doc.setParamValues(param_id, values)
            return {
                "param_name": param_name,
                "param_id": param_id,
                "count": len(values) if isinstance(values, list) else 1,
                "message": f"参数 {param_name} 已设置"
            }
        except Exception as e:
            raise RuntimeError(f"设置参数 {param_name}(ID={param_id}) 失败: {e}")

    def _cmd_list_parameters(self, params: dict) -> dict:
        """列出所有可用的参数类型"""
        return {
            "available_parameters": PARAM_CONSTANTS,
            "count": len(PARAM_CONSTANTS),
            "description": {
                "P_HEAD": "水头 (Hydraulic Head)",
                "P_HYDP": "水压 (Hydraulic Pressure)",
                "P_FLUX": "流量 (Flux)",
                "P_SOUF": "源汇项 (Source/Sink)",
                "P_VELX": "X方向流速 (X-Velocity)",
                "P_VELY": "Y方向流速 (Y-Velocity)",
                "P_VELZ": "Z方向流速 (Z-Velocity)",
                "P_SATU": "饱和度 (Saturation)",
                "P_WCONT": "含水量 (Water Content)",
                "P_CONC": "浓度 (Concentration)",
                "P_TEMP": "温度 (Temperature)",
                "P_DISP": "弥散 (Dispersion)",
                "P_CONDUCT": "渗透系数 (Hydraulic Conductivity)",
                "P_STORAT": "储水系数 (Storativity)",
                "P_POROS": "孔隙度 (Porosity)",
                "P_TRANS": "导水系数 (Transmissivity)",
                "P_BCHEAD": "定水头边界 (Fixed Head BC)",
                "P_BCFLUX": "定流量边界 (Fixed Flux BC)",
                "P_BCTRANS": "传输边界 (Transport BC)",
                "P_BCFLUID": "流体通量边界 (Fluid Flux BC)",
            }
        }

    # ============ 材料属性 ============

    def _cmd_get_material_properties(self, params: dict) -> dict:
        """获取材料属性"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        doc = self.doc
        material_id = params.get('material_id')

        # 尝试获取多种材料属性
        props = {}
        prop_names = {
            'P_CONDUCT': '渗透系数',
            'P_STORAT': '储水系数',
            'P_POROS': '孔隙度',
            'P_TRANS': '导水系数',
        }

        for name, desc in prop_names.items():
            p_id = PARAM_CONSTANTS.get(name)
            if p_id is not None:
                try:
                    values = doc.getParamValues(p_id)
                    if hasattr(values, 'tolist'):
                        values = values.tolist()
                    elif hasattr(values, '__iter__'):
                        values = list(values)
                    props[name] = {
                        "description": desc,
                        "values_sample": values[:20] if isinstance(values, list) else values,
                        "count": len(values) if isinstance(values, list) else 1
                    }
                except Exception:
                    props[name] = {"description": desc, "status": "不可用"}

        return {
            "materials": props,
            "available_properties": list(props.keys())
        }

    # ============ 结果数据 ============

    def _cmd_get_results(self, params: dict) -> dict:
        """获取模拟结果数据"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        if self.doc_type != 'dac':
            raise RuntimeError("结果数据仅适用于 DAC 文件")

        doc = self.doc
        param_name = params.get('param_name', 'P_HEAD')
        time_step = params.get('time_step', -1)  # -1 表示最后一个时间步

        param_id = PARAM_CONSTANTS.get(param_name.upper())
        if param_id is None:
            try:
                param_id = int(param_name)
            except ValueError:
                raise ValueError(f"未知参数: {param_name}")

        try:
            if time_step == -1:
                time_step = doc.getNumberOfTimeSteps() - 1

            values = doc.getResults(param_id, time_step)
            if hasattr(values, 'tolist'):
                values = values.tolist()
            elif hasattr(values, '__iter__'):
                values = list(values)

            numeric_values = [v for v in values if isinstance(v, (int, float))]

            return {
                "param_name": param_name,
                "time_step": time_step,
                "total_count": len(values) if isinstance(values, list) else 1,
                "values_sample": values[:20] if isinstance(values, list) else values,
                "statistics": {
                    "min": min(numeric_values) if numeric_values else None,
                    "max": max(numeric_values) if numeric_values else None,
                    "sum": sum(numeric_values) if numeric_values else None,
                    "avg": sum(numeric_values) / len(numeric_values) if numeric_values else None,
                } if numeric_values else {}
            }
        except Exception as e:
            raise RuntimeError(f"获取结果失败: {e}")

    def _cmd_get_time_steps_info(self, params: dict) -> dict:
        """获取时间步信息"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        if self.doc_type != 'dac':
            raise RuntimeError("时间步信息仅适用于 DAC 文件")

        doc = self.doc
        n_steps = doc.getNumberOfTimeSteps()

        steps = []
        for i in range(min(n_steps, 50)):
            try:
                ts_len = doc.getTimeStepLength(i)
                try:
                    ts_time = doc.getAbsoluteTime(i)
                except Exception:
                    ts_time = None
                steps.append({
                    "index": i,
                    "length": ts_len,
                    "absolute_time": ts_time
                })
            except Exception:
                steps.append({"index": i, "error": "无法读取"})

        return {
            "total_time_steps": n_steps,
            "steps_sample": steps,
            "count": len(steps)
        }

    # ============ 内核信息 ============

    def _cmd_get_kernel_info(self, params: dict) -> dict:
        """获取 FEFLOW 内核信息"""
        info = {}
        if ifm is not None:
            info["kernel_version"] = ifm.getKernelVersion()
            try:
                info["kernel_revision"] = ifm.getKernelRevision()
            except Exception:
                info["kernel_revision"] = "不可用"
        else:
            info["kernel_version"] = "IFM 模块未加载"
        info["feflow_root"] = FEFLOW_ROOT
        info["feflow_bin"] = FEFLOW_BIN
        info["python_version"] = sys.version
        return info

    # ============ 文档导出 ============

    def _cmd_export_results_csv(self, params: dict) -> dict:
        """导出结果为 CSV 文件"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        if self.doc_type != 'dac':
            raise RuntimeError("结果导出仅适用于 DAC 文件")

        output_path = params.get('output_path', '')
        if not output_path:
            raise ValueError("缺少输出路径 'output_path'")

        param_names = params.get('param_names', ['P_HEAD'])
        time_step = params.get('time_step', -1)

        doc = self.doc
        if time_step == -1:
            time_step = doc.getNumberOfTimeSteps() - 1

        import csv
        with open(output_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            header = ['NodeIndex']
            for pname in param_names:
                header.append(pname)
            writer.writerow(header)

            n_nodes = doc.getNumberOfNodes()

            # 获取所有参数值
            all_values = {}
            for pname in param_names:
                p_id = PARAM_CONSTANTS.get(pname.upper())
                if p_id is not None:
                    try:
                        values = doc.getResults(p_id, time_step)
                        if hasattr(values, 'tolist'):
                            values = values.tolist()
                        elif hasattr(values, '__iter__'):
                            values = list(values)
                        all_values[pname] = values
                    except Exception:
                        all_values[pname] = [None] * n_nodes

            for i in range(min(n_nodes, 10000)):
                row = [i]
                for pname in param_names:
                    vals = all_values.get(pname, [])
                    row.append(vals[i] if i < len(vals) else None)
                writer.writerow(row)

        return {
            "output_path": output_path,
            "message": f"结果已导出到 {output_path}"
        }

    def _cmd_export_results_shapefile(self, params: dict) -> dict:
        """导出结果为 Shapefile 格式"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        output_dir = params.get('output_dir', '')
        if not output_dir:
            raise ValueError("缺少输出目录 'output_dir'")

        os.makedirs(output_dir, exist_ok=True)

        doc = self.doc
        n_nodes = doc.getNumberOfNodes()
        n_elements = doc.getNumberOfElements()

        # 导出节点为点 shapefile
        self._write_node_shapefile(doc, output_dir, n_nodes)
        # 导出单元为多边形 shapefile
        self._write_element_shapefile(doc, output_dir, n_elements)

        return {
            "output_dir": output_dir,
            "node_count": n_nodes,
            "element_count": n_elements,
            "message": f"已导出节点和单元数据到 {output_dir}"
        }

    def _write_node_shapefile(self, doc, output_dir: str, n_nodes: int):
        """导出节点为点 shapefile"""
        # 使用简化方式：导出为 CSV（如果 shapefile 模块不可用）
        path = os.path.join(output_dir, 'nodes.csv')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('NodeIndex,X,Y,Z\n')
            for i in range(min(n_nodes, 50000)):
                try:
                    x = doc.getNodeX(i)
                    y = doc.getNodeY(i)
                    try:
                        z = doc.getNodeZ(i)
                    except Exception:
                        z = 0.0
                    f.write(f'{i},{x},{y},{z}\n')
                except Exception:
                    pass
        log(f"节点导出完成: {path}")

    def _write_element_shapefile(self, doc, output_dir: str, n_elements: int):
        """导出单元为多边形"""
        path = os.path.join(output_dir, 'elements.csv')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('ElementIndex,Node1,Node2,Node3,Node4,Node5,Node6\n')
            for i in range(min(n_elements, 50000)):
                try:
                    nodes = doc.getElementNodes(i)
                    nodes_str = ','.join(str(n) for n in nodes)
                    f.write(f'{i},{nodes_str}\n')
                except Exception:
                    pass
        log(f"单元导出完成: {path}")

    # ============ 网格操作辅助 ============

    def _cmd_get_mesh_stats(self, params: dict) -> dict:
        """获取网格统计信息"""
        if self.doc is None:
            raise RuntimeError("没有已加载的文档")

        doc = self.doc
        n_nodes = doc.getNumberOfNodes()
        n_elements = doc.getNumberOfElements()

        # 计算坐标范围
        x_min, x_max = float('inf'), float('-inf')
        y_min, y_max = float('inf'), float('-inf')

        sample_size = min(n_nodes, 1000)
        step = max(1, n_nodes // sample_size)

        for i in range(0, n_nodes, step):
            try:
                x = doc.getNodeX(i)
                y = doc.getNodeY(i)
                x_min = min(x_min, x)
                x_max = max(x_max, x)
                y_min = min(y_min, y)
                y_max = max(y_max, y)
            except Exception:
                pass

        return {
            "number_of_nodes": n_nodes,
            "number_of_elements": n_elements,
            "bbox": {
                "x_min": x_min if x_min != float('inf') else None,
                "x_max": x_max if x_max != float('-inf') else None,
                "y_min": y_min if y_min != float('inf') else None,
                "y_max": y_max if y_max != float('-inf') else None,
            }
        }


def main():
    """桥接服务主循环"""
    log("FEFLOW IFM 桥接服务启动中...")
    bridge = FEFLOWBridge()

    # 发送就绪信号
    send_response({"success": True, "event": "ready", "message": "FEFLOW 桥接服务已就绪"})

    # 读取命令循环（处理可能的 BOM 字符）
    for line in sys.stdin:
        line = line.strip()
        # 移除可能的 UTF-8 BOM
        if line.startswith('﻿'):
            line = line[1:]
        if not line:
            continue

        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as e:
            send_error("PARSE_ERROR", f"JSON 解析失败: {e}")
            continue

        method = cmd.get('method', '')

        # 退出命令
        if method == '__EXIT__':
            log("收到退出命令，关闭桥接服务")
            try:
                bridge._cmd_close_document({})
            except Exception:
                pass
            send_response({"success": True, "event": "exited"})
            break

        # 处理命令
        result = bridge.handle_command(cmd)
        send_response(result)

    log("FEFLOW IFM 桥接服务已停止")


if __name__ == '__main__':
    main()

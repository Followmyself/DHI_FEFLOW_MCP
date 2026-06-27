#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
FEFLOW 控制器
运行于 Python 3.10+ 环境，通过子进程桥接与 FEFLOW IFM API（Python 3.9）通信。
管理桥接子进程的生命周期，提供高层 API 供 MCP 服务层调用。
"""

import os
import sys
import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger('feflow_controller')


class FEFLOWController:
    """FEFLOW 控制器 - 管理 Python 3.9 桥接子进程"""

    def __init__(self, config: dict):
        self.config = config
        self.feflow_config = config.get('feflow', {})
        self.bridge_python = self.feflow_config.get('python_bridge', 'python')
        self.bridge_script = os.path.join(os.path.dirname(__file__), 'feflow_bridge.py')
        self.command_timeout = self.feflow_config.get('command_timeout', 30)

        # 子进程状态
        self._process: Optional[subprocess.Popen] = None
        self._lock = threading.RLock()
        self._ready = threading.Event()
        self._shutdown = False

        logger.info(f"FEFLOW 控制器已初始化，桥接脚本: {self.bridge_script}")
        logger.info(f"桥接 Python: {self.bridge_python}")

    def start(self) -> bool:
        """启动桥接子进程"""
        with self._lock:
            if self._process is not None:
                logger.info("桥接子进程已在运行")
                return True

            if not os.path.exists(self.bridge_script):
                logger.error(f"桥接脚本不存在: {self.bridge_script}")
                return False

            try:
                # 设置 FEFLOW 环境变量（确保以路径分隔符结尾）
                feflow_root = self.feflow_config.get('root', r'D:\专业软件')
                feflow_root = feflow_root.rstrip('\\/') + '\\'
                env = os.environ.copy()
                env['FEFLOW75_ROOT'] = feflow_root
                env['PYTHONIOENCODING'] = 'utf-8'

                logger.info(f"启动桥接子进程: {self.bridge_python} {self.bridge_script}")
                self._process = subprocess.Popen(
                    [self.bridge_python, '-u', self.bridge_script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding='utf-8',
                    bufsize=1,
                    env=env,
                )

                # 启动 stderr 读取线程
                self._stderr_thread = threading.Thread(
                    target=self._read_stderr,
                    daemon=True
                )
                self._stderr_thread.start()

                # 等待就绪信号（带超时）
                ready = self._read_ready(timeout=15)
                if not ready:
                    logger.error("桥接子进程启动超时")
                    self.stop()
                    return False

                logger.info("桥接子进程已就绪")
                return True

            except Exception as e:
                logger.error(f"启动桥接子进程失败: {e}")
                self._process = None
                return False

    def stop(self):
        """停止桥接子进程"""
        with self._lock:
            self._shutdown = True
            process = self._process
            self._process = None

        if process is not None and process.poll() is None:
            logger.info("正在关闭桥接子进程...")
            try:
                # 直接写入退出命令，不使用 _send_command（避免嵌套锁）
                try:
                    cmd_str = json.dumps({'method': '__EXIT__'}, ensure_ascii=False) + '\n'
                    process.stdin.write(cmd_str)
                    process.stdin.flush()
                except Exception:
                    pass  # stdin 可能已关闭
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.warning("子进程未在5秒内退出，强制终止")
                process.kill()
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                    process.wait(timeout=3)
                except Exception:
                    pass
            logger.info("桥接子进程已关闭")

    def is_running(self) -> bool:
        """检查桥接子进程是否运行"""
        if self._process is None:
            return False
        return self._process.poll() is None

    def _read_ready(self, timeout: float = 15) -> bool:
        """等待桥接子进程就绪信号"""
        if self._process is None:
            return False

        import time
        start = time.time()
        while time.time() - start < timeout:
            if self._process.poll() is not None:
                # 进程已退出
                stderr_output = self._process.stderr.read() if self._process.stderr else ''
                logger.error(f"桥接子进程已退出，stderr: {stderr_output}")
                return False

            try:
                line = self._process.stdout.readline()
                if not line:
                    continue
                response = json.loads(line.strip())
                if response.get('event') == 'ready':
                    return True
            except json.JSONDecodeError:
                logger.warning(f"无法解析就绪信号: {line.strip()}")
                continue
            except Exception as e:
                logger.warning(f"读取就绪信号时出错: {e}")
                continue

        return False

    def _read_stderr(self):
        """读取子进程 stderr 日志"""
        if self._process is None or self._process.stderr is None:
            return
        try:
            for line in self._process.stderr:
                if self._shutdown:
                    break
                line = line.strip()
                if line:
                    logger.debug(f"[FEFLOW-BRIDGE] {line}")
        except Exception:
            pass

    def _send_command(self, cmd: dict) -> dict:
        """发送命令到桥接子进程并获取响应"""
        if not self.is_running():
            raise RuntimeError("桥接子进程未运行")

        with self._lock:
            try:
                # 发送命令
                cmd_str = json.dumps(cmd, ensure_ascii=False) + '\n'
                self._process.stdin.write(cmd_str)
                self._process.stdin.flush()

                # 读取响应
                while True:
                    line = self._process.stdout.readline()
                    if not line:
                        raise RuntimeError("桥接子进程意外退出")

                    try:
                        response = json.loads(line.strip())
                        return response
                    except json.JSONDecodeError:
                        logger.warning(f"非 JSON 输出: {line.strip()}")
                        continue

            except BrokenPipeError:
                raise RuntimeError("与桥接子进程通信中断")
            except Exception as e:
                raise RuntimeError(f"发送命令失败: {e}")

    def execute(self, method: str, params: dict = None) -> dict:
        """执行 FEFLOW 操作"""
        if params is None:
            params = {}

        cmd = {
            'method': method,
            'params': params
        }

        try:
            response = self._send_command(cmd)
            return response
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "CONTROLLER_ERROR", "message": str(e)}
            }

    # ============ 高层 API ============

    def load_document(self, path: str) -> dict:
        """加载 FEFLOW 模型文件"""
        return self.execute('load_document', {'path': path})

    def save_document(self, path: str = None) -> dict:
        """保存当前模型"""
        params = {}
        if path:
            params['path'] = path
        return self.execute('save_document', params)

    def close_document(self) -> dict:
        """关闭当前模型"""
        return self.execute('close_document')

    def get_model_info(self) -> dict:
        """获取模型综合信息"""
        return self.execute('get_model_info')

    def get_number_of_nodes(self) -> dict:
        """获取节点数"""
        return self.execute('get_number_of_nodes')

    def get_number_of_elements(self) -> dict:
        """获取单元数"""
        return self.execute('get_number_of_elements')

    def get_node_coordinates(self, node_index: int = None,
                             start_index: int = None,
                             end_index: int = None) -> dict:
        """获取节点坐标"""
        params = {}
        if node_index is not None:
            params['node_index'] = node_index
        if start_index is not None:
            params['start_index'] = start_index
        if end_index is not None:
            params['end_index'] = end_index
        return self.execute('get_node_coordinates', params)

    def get_element_nodes(self, element_index: int = None,
                          start_index: int = None,
                          end_index: int = None) -> dict:
        """获取单元节点连接"""
        params = {}
        if element_index is not None:
            params['element_index'] = element_index
        if start_index is not None:
            params['start_index'] = start_index
        if end_index is not None:
            params['end_index'] = end_index
        return self.execute('get_element_nodes', params)

    def get_param_values(self, param_name: str) -> dict:
        """获取参数值"""
        return self.execute('get_param_values', {'param_name': param_name})

    def set_param_values(self, param_name: str, values: list) -> dict:
        """设置参数值"""
        return self.execute('set_param_values', {
            'param_name': param_name,
            'values': values
        })

    def list_parameters(self) -> dict:
        """列出可用参数"""
        return self.execute('list_parameters')

    def get_material_properties(self) -> dict:
        """获取材料属性"""
        return self.execute('get_material_properties')

    def get_results(self, param_name: str = 'P_HEAD',
                    time_step: int = -1) -> dict:
        """获取模拟结果"""
        return self.execute('get_results', {
            'param_name': param_name,
            'time_step': time_step
        })

    def get_time_steps_info(self) -> dict:
        """获取时间步信息"""
        return self.execute('get_time_steps_info')

    def get_kernel_info(self) -> dict:
        """获取 FEFLOW 内核信息"""
        return self.execute('get_kernel_info')

    def get_mesh_stats(self) -> dict:
        """获取网格统计信息"""
        return self.execute('get_mesh_stats')

    def export_results_csv(self, output_path: str,
                           param_names: list = None,
                           time_step: int = -1) -> dict:
        """导出结果为 CSV"""
        params = {'output_path': output_path, 'time_step': time_step}
        if param_names:
            params['param_names'] = param_names
        return self.execute('export_results_csv', params)

    def export_results_shapefile(self, output_dir: str) -> dict:
        """导出结果为 shapefile"""
        return self.execute('export_results_shapefile', {'output_dir': output_dir})

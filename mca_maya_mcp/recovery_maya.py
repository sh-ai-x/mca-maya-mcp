"""Maya-side recovery payload; launched explicitly by the recovery helper.

Never edits installed modules, scene nodes, security settings, or user tabs.
Opens MCA Editor if its API is not registered. It may restore its own tabs.
"""
import json
import os
from pathlib import Path
import traceback


def restore(result_path, token):
    def write(**data):
        data.update(token=token, pid=os.getpid())
        path = Path(result_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding='utf-8')

    try:
        import maya.cmds as cmds
        from PySide2.QtCore import QTimer
        from PySide2.QtWidgets import QApplication
        from mca_core import editor_api_server as server
        from mca_core.editor_api import get_api

        if cmds.about(batch=True):
            raise RuntimeError('Recovery must run in interactive Maya 2024.')
        if get_api() is None:
            from mca_maya.maya_window import show_mca_editor
            show_mca_editor()
        if get_api() is None:
            raise RuntimeError('MCA Editor did not register its API.')
        # Repair an inconsistent running flag only when its old thread is dead.
        thread = getattr(server, '_server_thread', None)
        if server.is_running() and (thread is None or not thread.is_alive()):
            server.stop_server()
        server.start_server()
        timer = getattr(server, '_mca_restore_timer', None)
        if timer is None:
            timer = QTimer(QApplication.instance())
            timer.setInterval(50)
            timer.timeout.connect(server.drain_queue)
            server._mca_restore_timer = timer
        timer.start()
        attempts = [0]

        def verify():
            try:
                port = server.get_port()
                if not server.is_running() or not port:
                    attempts[0] += 1
                    if attempts[0] < 20:
                        QTimer.singleShot(250, verify)
                        return
                    raise RuntimeError('MCA API did not bind a port within 5 seconds.')
                server._write_discovery_file(port)
                discovery = json.loads(Path(server._DISCOVERY_FILE).read_text(encoding='utf-8'))
                if discovery.get('pid') != os.getpid() or discovery.get('port') != port:
                    raise RuntimeError('Discovery file does not identify this Maya process.')
                write(success=True, port=port, discovery=server._DISCOVERY_FILE,
                      dispatcher_active=timer.isActive())
                print('MCA API recovery completed; port:', port)
            except Exception:
                write(success=False, error=traceback.format_exc())

        QTimer.singleShot(250, verify)
    except Exception:
        write(success=False, error=traceback.format_exc())


if __name__ == '__main__':
    restore(_MCA_RECOVERY_RESULT, _MCA_RECOVERY_TOKEN)

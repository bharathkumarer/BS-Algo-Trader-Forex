"""Windows Task Scheduler integration for auto-start."""

import logging
import subprocess
import sys

logger = logging.getLogger("bs_algo.scheduler")

TASK_NAME = "BS_Algo_Trader"


class Scheduler:
    """Create / remove a Windows Task Scheduler entry."""

    @staticmethod
    def enable_auto_start(python_path: str, main_path: str, project_dir: str) -> dict:
        """Create a scheduled task to run the app at 9:10 AM on weekdays.

        Returns {"success": True} or {"success": False, "error": "..."}.
        """
        # Build the command that Task Scheduler will run
        if getattr(sys, "frozen", False):
            # PyInstaller exe — run the exe directly
            run_cmd = f'"{python_path}" --scheduled'
        else:
            run_cmd = f'"{python_path}" "{main_path}" --scheduled'

        # Wrap in cmd /c with cd to set working directory
        task_cmd = f'cmd /c "cd /d {project_dir} && {run_cmd}"'

        args = [
            "schtasks", "/create",
            "/tn", TASK_NAME,
            "/tr", task_cmd,
            "/sc", "weekly",
            "/d", "MON,TUE,WED,THU,FRI",
            "/st", "09:10",
            "/f",  # force overwrite if exists
        ]

        try:
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                logger.info("Auto-start scheduled task created")
                return {"success": True}
            else:
                error = result.stderr.strip() or "Unknown error"
                logger.error(f"Failed to create scheduled task: {error}")
                return {"success": False, "error": error}
        except Exception as e:
            logger.error(f"Failed to create scheduled task: {e}")
            return {"success": False, "error": str(e)}

    @staticmethod
    def disable_auto_start() -> dict:
        """Remove the scheduled task.

        Returns {"success": True} or {"success": False, "error": "..."}.
        """
        args = ["schtasks", "/delete", "/tn", TASK_NAME, "/f"]

        try:
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                logger.info("Auto-start scheduled task removed")
                return {"success": True}
            else:
                error = result.stderr.strip() or "Unknown error"
                logger.error(f"Failed to remove scheduled task: {error}")
                return {"success": False, "error": error}
        except Exception as e:
            logger.error(f"Failed to remove scheduled task: {e}")
            return {"success": False, "error": str(e)}

    @staticmethod
    def is_auto_start_enabled() -> bool:
        """Check if the scheduled task exists."""
        args = ["schtasks", "/query", "/tn", TASK_NAME]
        try:
            result = subprocess.run(args, capture_output=True, text=True)
            return result.returncode == 0
        except Exception:
            return False

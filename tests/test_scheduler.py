# tests/test_scheduler.py
import os, sys, pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from bs_algo.engine.scheduler import Scheduler


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_enable_auto_start_calls_schtasks(mock_run):
    mock_run.return_value = MagicMock(returncode=0, stderr="")
    result = Scheduler.enable_auto_start(
        python_path="/usr/bin/python",
        main_path="/app/main.py",
        project_dir="/app"
    )
    assert result["success"] is True
    mock_run.assert_called_once()
    call_args = mock_run.call_args[0][0]
    assert "schtasks" in call_args[0].lower() or call_args[0] == "schtasks"
    cmd_str = " ".join(call_args)
    assert "BS_Algo_Trader" in cmd_str
    assert "--scheduled" in cmd_str


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_disable_auto_start_calls_schtasks_delete(mock_run):
    mock_run.return_value = MagicMock(returncode=0, stderr="")
    result = Scheduler.disable_auto_start()
    assert result["success"] is True
    call_args = mock_run.call_args[0][0]
    cmd_str = " ".join(call_args)
    assert "/delete" in cmd_str.lower()
    assert "BS_Algo_Trader" in cmd_str


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_enable_returns_error_on_failure(mock_run):
    mock_run.return_value = MagicMock(returncode=1, stderr="Access denied")
    result = Scheduler.enable_auto_start(
        python_path="/usr/bin/python",
        main_path="/app/main.py",
        project_dir="/app"
    )
    assert result["success"] is False
    assert "Access denied" in result["error"]


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_is_auto_start_enabled(mock_run):
    mock_run.return_value = MagicMock(returncode=0)
    assert Scheduler.is_auto_start_enabled() is True

    mock_run.return_value = MagicMock(returncode=1)
    assert Scheduler.is_auto_start_enabled() is False

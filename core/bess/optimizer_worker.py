"""Pure optimizer subprocess: no controllers, HA connections or hardware writes."""

import logging
import os
import pickle
import subprocess
import sys
import threading
from dataclasses import replace
from types import MappingProxyType


class OptimizerProcess:
    def __init__(self, timeout=900):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._process = None
        self._closed = False

    def __call__(self, **kwargs):
        from . import time_utils

        # The live controller carries a read-only mapping that pickle cannot
        # transfer. Copy only that mapping at the process boundary; never
        # modify the controller's shared capabilities.
        capabilities = kwargs.get("capabilities")
        if capabilities is not None:
            kwargs["capabilities"] = replace(
                capabilities, intent_to_mode=dict(capabilities.intent_to_mode)
            )
        payload = pickle.dumps((str(time_utils.TIMEZONE), kwargs))
        with self._lock:
            if self._closed:
                raise RuntimeError("Optimizer worker is closed")
            if self._process is not None:
                raise RuntimeError("Optimizer worker already busy")
            env = dict(os.environ)
            for name in (
                "OPENBLAS_NUM_THREADS",
                "OMP_NUM_THREADS",
                "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS",
            ):
                env[name] = "1"
            process = subprocess.Popen(
                [sys.executable, "-m", "core.bess.optimizer_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            self._process = process
        try:
            output, errors = process.communicate(payload, timeout=self.timeout)
            if errors:
                logging.getLogger(__name__).info(
                    "Optimizer worker:\n%s", errors.decode(errors="replace")
                )
            if process.returncode:
                raise RuntimeError(
                    f"Optimizer worker exited with code {process.returncode}"
                )
            return pickle.loads(output)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise TimeoutError(
                f"Optimizer exceeded {self.timeout:g}-second time budget"
            ) from None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            with self._lock:
                self._process = None

    def close(self):
        with self._lock:
            self._closed = True
            process = self._process
            if process is not None and process.poll() is None:
                process.kill()
        if process is not None:
            process.wait(timeout=5)


def main():
    # Set resource limits before importing numpy or the optimizer.
    if hasattr(os, "nice"):
        os.nice(10)
    if hasattr(os, "sched_getaffinity"):
        allowed = os.sched_getaffinity(0)
        os.sched_setaffinity(0, {max(allowed)})
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    logging.info(
        "Optimizer process pid=%s, nice=%s, allowed_cpus=%s",
        os.getpid(),
        os.nice(0) if hasattr(os, "nice") else None,
        sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
    )
    from . import time_utils
    from .dp_battery_algorithm import optimize_battery_schedule

    timezone, kwargs = pickle.load(sys.stdin.buffer)
    time_utils.set_timezone(timezone)
    capabilities = kwargs.get("capabilities")
    if capabilities is not None:
        kwargs["capabilities"] = replace(
            capabilities, intent_to_mode=MappingProxyType(capabilities.intent_to_mode)
        )
    result = optimize_battery_schedule(**kwargs)
    pickle.dump(result, sys.stdout.buffer)


if __name__ == "__main__":
    main()

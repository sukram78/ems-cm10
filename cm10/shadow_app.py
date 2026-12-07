"""Start EMS with only local CM10 control and direct data providers."""

import os
from pathlib import Path


def main():
    if not Path("/data/bess_settings.json").is_file():
        raise ValueError("CM10 settings file is missing")
    for name in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN", "HA_URL", "HA_TOKEN", "HA_TEST_MODE"):
        os.environ.pop(name, None)
    os.environ.update(BESS_CM10_STANDALONE="1", BESS_SHADOW_AUDIT="/data/cm10-shadow-intents.jsonl",
                      BESS_VERSION=("11.0.0-m21-cm10" if os.environ.get('BESS_RS485_COMMAND_MODE')=='execute'
                                    else "11.0.0-m21-cm10-shadow"), PYTHONDONTWRITEBYTECODE="1")
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[name] = "1"

    # Import only after mandatory mode and secrets have been set. Importing app
    # starts the existing BESS background lifecycle; never use multiple workers.
    import app
    import uvicorn

    from cm10.shadow_io import CM10LocalController

    if not isinstance(app.bess_controller.ha_controller, CM10LocalController):
        raise RuntimeError("CM10 local controller required")
    uvicorn.run(app.app, host="127.0.0.1", port=8081, workers=1)


if __name__ == "__main__":
    main()

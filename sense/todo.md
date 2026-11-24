# ToDo


- locate phone
- conduct the survey

## commands

`arduino-cli monitor -p /dev/ttyUSB0 -c baudrate=115200`
`uv run guided_survey.py /dev/ttyUSB0 guided_survey.csv --mac 02:2d:6a:46:45:25`
`uv run python logger.py /dev/ttyUSB0 pose_check.csv --manual --label pose_check`
`uv run python localise_moving.py mac_check.csv --mac 34:1c:f0:70:42:a3 --show-dropped`
`uv run python localise_moving.py mac_check.csv --list`
`uv run python logger.py /dev/ttyUSB0 mac_check.csv --label mac_check`

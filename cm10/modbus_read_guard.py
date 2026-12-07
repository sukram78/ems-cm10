"""Transport-level allowlist for the bounded read-only RTU probe."""


def read_only_packet_guard(sent, data):
    if sent and (len(data) < 2 or not 1 <= data[0] <= 247 or data[1] not in (3, 4)):
        raise PermissionError("Probe permits only addressed FC03/FC04 read frames")
    return data

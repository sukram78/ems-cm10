"""Local bounded Unix socket client. Commands are never retried automatically."""
import json
import socket
import time
import uuid


class CommandClient:
    def __init__(self, path, mode='preview'):
        if mode not in ('preview','execute'):
            raise ValueError('Command mode must be preview or execute')
        self.path, self.mode = str(path), mode

    def call(self, operation, arguments):
        request = {'id':uuid.uuid4().hex,'mode':self.mode,'operation':operation,
                   'arguments':arguments,'expires_monotonic':time.monotonic()+8}
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as stream:
            stream.settimeout(9)
            stream.connect(self.path)
            stream.sendall(json.dumps(request).encode()+b'\n')
            reply = b''
            while b'\n' not in reply:
                data = stream.recv(4096)
                if not data or len(reply)+len(data)>16384:
                    raise RuntimeError('Incomplete/oversized RTU reply; command state is unknown')
                reply += data
        response = json.loads(reply.split(b'\n',1)[0])
        if response.get('id') != request['id'] or response.get('ok') is not True:
            raise RuntimeError('RTU command failed: '+str(response.get('error','invalid acknowledgement')))
        if self.mode == 'preview' and response.get('sent') is not False:
            raise RuntimeError('Unexpected execution acknowledgement in shadow mode')
        return response

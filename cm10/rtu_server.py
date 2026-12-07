"""Synchronous command processing in the UART owner's event loop."""
import json
import socket
import time
from pathlib import Path

from cm10.modbus_read_guard import read_only_packet_guard
from cm10.rtu_commands import invoke, plan, validate_request, validate_write
from cm10.extended_profile import decode_firmware


class SerialRegisterIO:
    def __init__(self, client, permit):
        self.client, self.permit = client, permit

    def read_holding(self, address, count):
        reply = self.client.read_holding_registers(address,count=count,device_id=1)
        if reply is None or reply.isError() or len(reply.registers)!=count:
            raise RuntimeError('Invalid Modbus holding reply')
        return reply.registers

    def write_single(self, address, value):
        validate_write(address,[value],False)
        self.permit.require()
        reply = self.client.write_register(address,value,device_id=1)
        if reply is None or reply.isError() or reply.address!=address or reply.registers!=[value]:
            raise RuntimeError('Unconfirmed FC06 write; do not retry blindly')

    def write_multiple(self, address, values):
        validate_write(address,values,True)
        self.permit.require()
        reply = self.client.write_registers(address,values,device_id=1)
        if reply is None or reply.isError() or reply.address!=address or reply.count!=len(values):
            raise RuntimeError('Unconfirmed FC16 write; do not retry blindly')


def packet_guard(sent, data, permit):
    if not sent or len(data)>=2 and data[1] in (3,4):
        return read_only_packet_guard(sent,data)
    if len(data)<8 or data[0]!=1:
        raise PermissionError('Invalid write frame')
    permit.require()
    address = int.from_bytes(data[2:4],'big')
    if data[1]==6 and len(data)==8:
        validate_write(address,[int.from_bytes(data[4:6],'big')],False)
    elif data[1]==16 and len(data)>=9:
        count = int.from_bytes(data[4:6],'big')
        if data[6]!=count*2 or len(data)!=9+count*2:
            raise PermissionError('Invalid FC16 frame length')
        validate_write(address,[int.from_bytes(data[i:i+2],'big') for i in range(7,7+count*2,2)],True)
    else:
        raise PermissionError('Unapproved Modbus function')
    return data


class CommandServer:
    def __init__(self, path, reader, io, audit, permit):
        self.path, self.reader, self.io, self.audit, self.permit = Path(path),reader,io,Path(audit),permit
        self.path.unlink(missing_ok=True)
        self.socket = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.socket.bind(str(self.path))
        self.path.chmod(0o600)
        self.socket.listen(4)
        self.seen = {}

    def record(self, event):
        with self.audit.open('a') as stream:
            stream.write(json.dumps(dict(event,timestamp_unix=time.time()))+'\n')
            stream.flush()

    def handle(self, request):
        validate_request(request)
        identity = request['id']
        if identity in self.seen:
            raise ValueError('Duplicate command ID; query state before issuing a new command')
        self.seen[identity]=True
        if len(self.seen)>512:
            del self.seen[next(iter(self.seen))]
        snapshot = self.reader.read_extended()
        writes = plan(snapshot,request['operation'],request['arguments'])
        result = {'id':identity,'ok':True,'sent':False,'mode':request['mode'],'writes':writes,
                  'operation':request['operation']}
        self.record(dict(result,phase='prepared'))
        if request['mode']=='execute':
            self.permit.require()
            # Fresh firmware check before entering any actual register writes.
            words = self.io.read_holding(9,5)
            if decode_firmware(dict(zip(range(9,14),words)))['firmware_identity'] != snapshot['extended']['firmware_identity']:
                raise PermissionError('Inverter firmware identity changed')
            invoke(self.io,request['operation'],request['arguments'])
            result['sent']=True
        self.record(dict(result,phase='completed'))
        return result

    def serve_once(self, timeout):
        self.socket.settimeout(timeout)
        try:
            connection,_ = self.socket.accept()
        except socket.timeout:
            return
        request = {}
        with connection:
            connection.settimeout(0.5)
            try:
                payload=b''
                while b'\n' not in payload:
                    chunk=connection.recv(4096)
                    if not chunk or len(payload)+len(chunk)>4096:
                        raise ValueError('Incomplete/oversized command')
                    payload+=chunk
                request=json.loads(payload.split(b'\n',1)[0])
                if not isinstance(request,dict):
                    raise ValueError('Command must be an object')
                reply=self.handle(request)
            except Exception as exc:
                reply={'id':request.get('id') if isinstance(request,dict) else None,'ok':False,
                       'error':type(exc).__name__+': '+str(exc)[:240]}
                self.record(dict(reply,phase='failed',state='unknown_if_execute'))
            try:
                connection.sendall(json.dumps(reply).encode()+b'\n')
            except OSError:
                pass  # No retry: caller must reconcile hardware after a lost ack.

    def close(self):
        self.socket.close()
        self.path.unlink(missing_ok=True)

import json
import time
import stat
from types import SimpleNamespace

import pytest

from cm10.extended_profile import decode_extended,decode_firmware
from cm10.rtu_commands import PlanRegisters, WritePermit, plan, validate_request, validate_write
from cm10.rtu_server import CommandServer, packet_guard, SerialRegisterIO


def raw_profile():
    holding = {a:0 for a in range(3036,3060)}
    holding.update({3036:100,3047:100,3048:100,3049:1,3067:10,3307:140,3308:130})
    holding.update(dict(zip(range(9,14),[17486,12590,12288,23106,17475])))
    inputs = {a:0 for a in list(range(3051,3055))+list(range(3069,3079))+list(range(3127,3133))+list(range(3027,3036))}
    inputs.update({3052:1000,3070:1200,3074:1300,3078:1400,3128:1500,3132:1600,3027:65526})
    extended = decode_extended(inputs,holding)
    return {'extended':extended,'holding':extended['holding'],'inputs':inputs}


@pytest.mark.parametrize('operation,arguments,expected',[
    ('set_charging_power_rate',{'rate':55},(6,3047,[55])),
    ('set_discharging_power_rate',{'rate':32},(6,3036,[32])),
    ('set_charge_stop_soc',{'value':80},(6,3048,[80])),
    ('set_discharge_stop_soc',{'value':20},(6,3067,[20])),
    ('set_grid_charge',{'enable':False},(6,3049,[0])),
    ('set_growatt_export_limit',{'curtail':False},(6,3308,[130])),
    ('set_growatt_export_limit',{'curtail':True},(6,3308,[0])),
    ('set_tou_segment_via_entities',dict(segment_id=1,batt_mode='battery_first',start_time='23:45',end_time='23:59',enabled=True),
     (16,3038,[0xB72D,0x173B])),
    ('disable_tou_segment_via_entities',{'segment_id':9},(16,3058,[0,0])),
])
def test_shadow_plan_matches_wire_contract_without_changing_snapshot(operation,arguments,expected):
    snapshot=raw_profile()
    before=json.dumps(snapshot,sort_keys=True)
    writes=plan(snapshot,operation,arguments)
    assert writes==[dict(zip(('function','address','words'),expected))]
    assert json.dumps(snapshot,sort_keys=True)==before


def test_extended_decoding_keeps_energy_units_and_signed_current():
    data=raw_profile()['extended']
    assert data['values']['lifetime_battery_charged']==160
    assert data['values']['current_l1']==-1
    assert data['values']['growatt_export_limit_value']==13
    assert len(data['segments'])==9


def test_observed_standby_prefix_keeps_verified_profile_and_live_values():
    data=raw_profile()
    holding={int(k):v for k,v in data['holding'].items()}
    holding[9]=0x7878
    result=decode_extended(data['inputs'],holding)
    assert result['firmware']=='xx1.0\0ZBDC'
    assert result['firmware_identity']=='DN1.0\0ZBDC'
    assert result['firmware_prefix_state']=='standby_marker'
    assert result['values']==data['extended']['values']


@pytest.mark.parametrize('address,value',[(9,0x4142),(10,0x322e),(12,0x4142),(13,0x4142)])
def test_standby_support_does_not_accept_other_models_or_builds(address,value):
    holding={int(k):v for k,v in raw_profile()['holding'].items()}
    holding[9]=0x7878
    holding[address]=value
    with pytest.raises(ValueError):decode_firmware(holding)


def test_execute_identity_check_allows_only_known_standby_transition(tmp_path):
    snapshot=raw_profile()
    io=PlanRegisters(snapshot['holding'])
    io.words[9]=0x7878
    server=CommandServer.__new__(CommandServer)
    server.reader=SimpleNamespace(read_extended=lambda:snapshot)
    server.io=io
    server.permit=SimpleNamespace(require=lambda:None)
    server.audit=tmp_path/'audit.jsonl'
    server.seen={}
    result=server.handle(dict(id='memory-standby-only',mode='execute',operation='set_charging_power_rate',
                             arguments={'rate':65},expires_monotonic=time.monotonic()+8))
    assert result['sent'] is True and io.words[3047]==65


@pytest.mark.parametrize('address,words,multiple',[(3037,[10],False),(122,[1],False),
    (3308,[1001],False),(3048,[0],False),(3047,[101],False),(3038,[0,0,0],True),
    (3047,[0,0],True),(3049,[True],False),(3038,[0xFFFF,0],True)])
def test_outside_verified_subset_is_rejected(address,words,multiple):
    with pytest.raises((PermissionError,ValueError)):
        validate_write(address,words,multiple)


def test_packet_barrier_denies_writes_even_if_call_site_is_bypassed():
    with pytest.raises(PermissionError):
        packet_guard(True,bytes.fromhex('01060be700320000'),WritePermit())
    assert packet_guard(True,bytes.fromhex('01030bdc00010000'),WritePermit())[1]==3


def test_absent_startup_permit_cannot_be_armed():
    with pytest.raises(PermissionError): WritePermit().require()


@pytest.mark.parametrize('change,allowed', [('timed',True),('commissioned',True),('expired',False),
    ('unarmed',False),('ha_running',False),('wrong_profile',False),('nonroot',False),('writable',False),('symlink',False)])
def test_permit_requires_explicit_owner_state_and_valid_lifetime(change,allowed):
    content=dict(armed=True,ha_bess_paused=True,profile='growatt_gen4_dn1',valid_until_unix=110)
    info=SimpleNamespace(st_mode=stat.S_IFREG|0o644,st_uid=0)
    if change=='commissioned':content.update(valid_until_unix=None,commissioned=True)
    if change=='expired':content['valid_until_unix']=99
    if change=='unarmed':content['armed']=False
    if change=='ha_running':content['ha_bess_paused']=False
    if change=='wrong_profile':content['profile']='another_inverter'
    if change=='nonroot':info.st_uid=1000
    if change=='writable':info.st_mode|=0o020
    if change=='symlink':info.st_mode=stat.S_IFLNK|0o777
    permit=WritePermit(clock=lambda:100)
    permit.path=SimpleNamespace(lstat=lambda:info,read_text=lambda:json.dumps(content))
    if allowed:permit.require()
    else:
        with pytest.raises(PermissionError):permit.require()


def test_packet_guard_accepts_only_verified_framing_after_permit():
    permit=SimpleNamespace(require=lambda:None)
    for frame in ('01060be700320000','01100bde000204b72d173b0000'):
        assert packet_guard(True,bytes.fromhex(frame),permit)==bytes.fromhex(frame)
    for frame in ('0106007a00010000','00100bde000204b72d173b0000','01100bde000204b72d0000'):
        with pytest.raises((PermissionError,ValueError)):packet_guard(True,bytes.fromhex(frame),permit)


@pytest.mark.parametrize('change',['expired','future','nan','operation','mode','id'])
def test_expired_or_invalid_commands_are_not_queued(change):
    request=dict(id='one',mode='preview',operation='set_grid_charge',arguments={'enable':True},expires_monotonic=102)
    if change=='expired':request['expires_monotonic']=99
    if change=='future':request['expires_monotonic']=111
    if change=='nan':request['expires_monotonic']=float('nan')
    if change=='operation':request['operation']='raw_write'
    if change=='mode':request['mode']='later'
    if change=='id':request['id']=''
    with pytest.raises(ValueError):validate_request(request,now=100)


def test_server_preview_never_calls_real_io_and_execute_requires_permit(tmp_path):
    class NoHardware:
        def __getattr__(self,name):raise AssertionError('No serial calls allowed')
    server=CommandServer.__new__(CommandServer)
    server.reader=SimpleNamespace(read_extended=raw_profile)
    server.io=NoHardware()
    server.permit=WritePermit()
    server.audit=tmp_path/'audit.jsonl'
    server.seen={}
    request=dict(id='preview',mode='preview',operation='set_grid_charge',arguments={'enable':True},expires_monotonic=time.monotonic()+8)
    assert server.handle(request)['sent'] is False
    with pytest.raises(ValueError):server.handle(request)
    request.update(id='execute',mode='execute')
    with pytest.raises(PermissionError):server.handle(request)


def test_execute_on_memory_io_requires_confirmation_and_shares_plan(tmp_path):
    snapshot=raw_profile()
    io=PlanRegisters(snapshot['holding'])
    server=CommandServer.__new__(CommandServer)
    server.reader=SimpleNamespace(read_extended=lambda:snapshot)
    server.io=io
    server.permit=SimpleNamespace(require=lambda:None)
    server.audit=tmp_path/'audit.jsonl'
    server.seen={}
    result=server.handle(dict(id='memory-only',mode='execute',operation='set_charging_power_rate',
                             arguments={'rate':65},expires_monotonic=time.monotonic()+8))
    assert result['sent'] is True
    assert io.writes==result['writes']


def test_serial_exception_or_timeout_does_not_retry():
    calls=[]
    def write(*args,**kwargs):
        calls.append(args)
        return SimpleNamespace(isError=lambda:True)
    io=SerialRegisterIO(SimpleNamespace(write_register=write),SimpleNamespace(require=lambda:None))
    with pytest.raises(RuntimeError):io.write_single(3047,50)
    assert len(calls)==1

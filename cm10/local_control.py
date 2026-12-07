"""Existing BESS controller methods routed through the single UART owner."""

class LocalControlMixin:
    def set_bdc_enabled(self, enabled):
        self._cm10_command('set_bdc_enabled', {'enabled': enabled})

    def _cm10_command(self, operation, arguments):
        inverter = self._settings_store.get_section('inverter')
        if inverter.get('platform') != 'solax_modbus_growatt_min' or inverter.get('control_mode','tou') != 'tou':
            raise PermissionError('CM10 control is restricted to the verified Growatt TOU profile')
        self._rs485_reader.read_extended()
        response = self._rtu_client.call(operation,arguments)
        self._record_local_intent(response,arguments)

    def set_charging_power_rate(self, rate):
        if self._rtu_client is None:
            return super().set_charging_power_rate(rate)
        self._cm10_command('set_charging_power_rate',{'rate':rate})

    def set_discharging_power_rate(self, rate):
        if self._rtu_client is None:
            return super().set_discharging_power_rate(rate)
        self._cm10_command('set_discharging_power_rate',{'rate':rate})

    def set_charge_stop_soc(self, charge_stop_soc):
        if self._rtu_client is None:
            return super().set_charge_stop_soc(charge_stop_soc)
        self._cm10_command('set_charge_stop_soc',{'value':charge_stop_soc})

    def set_discharge_stop_soc(self, discharge_stop_soc):
        if self._rtu_client is None:
            return super().set_discharge_stop_soc(discharge_stop_soc)
        self._cm10_command('set_discharge_stop_soc',{'value':discharge_stop_soc})

    def set_grid_charge(self, enable):
        if self._rtu_client is None:
            return super().set_grid_charge(enable)
        self._cm10_command('set_grid_charge',{'enable':enable})

    def set_growatt_export_limit(self, curtail):
        if self._rtu_client is None:
            return super().set_growatt_export_limit(curtail)
        limit = self._settings_store.get_section('battery').get('peak_export_limit_kw', 13)
        self._cm10_command('set_growatt_export_limit',{'curtail':curtail,'limit_kw':limit})

    def set_tou_segment_via_entities(self, segment_id, batt_mode, start_time, end_time, enabled):
        if self._rtu_client is None:
            return super().set_tou_segment_via_entities(segment_id,batt_mode,start_time,end_time,enabled)
        self._cm10_command('set_tou_segment_via_entities',dict(segment_id=segment_id,batt_mode=batt_mode,
                            start_time=start_time,end_time=end_time,enabled=enabled))

    def disable_tou_segment_via_entities(self, segment_id):
        if self._rtu_client is None:
            return super().disable_tou_segment_via_entities(segment_id)
        self._cm10_command('disable_tou_segment_via_entities',{'segment_id':segment_id})

    def read_tou_segments_from_entities(self):
        if self._rtu_client is None:
            return super().read_tou_segments_from_entities()
        return self._rs485_reader.read_extended()['extended']['segments']

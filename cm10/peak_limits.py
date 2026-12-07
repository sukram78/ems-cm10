"""User-selected Growatt peak limits, serialized with schedule updates."""
from cm10.growatt import peak_limit_word


def update_peak_limits(bess_controller, payload):
    keys = {'peakImportLimitKw': 'peak_import_limit_kw',
            'peakExportLimitKw': 'peak_export_limit_kw'}
    if not payload or set(payload) - keys.keys():
        raise ValueError('Ange import- eller exportgräns')
    updates = {keys[key]: peak_limit_word(value) / 10 for key, value in payload.items()}
    controller = bess_controller.ha_controller
    system = bess_controller.system
    if getattr(controller, 'cm10_transport', False) is not True or controller.shadow_mode:
        raise PermissionError('Effektgränser kräver aktiv direktstyrning')
    with system._schedule_update_lock:
        # A fresh telemetry read is required even if requested values match.
        values = controller._rs485_reader.read_extended()['extended']['values']
        import_kw = updates.get('peak_import_limit_kw')
        export_kw = updates.get('peak_export_limit_kw')
        if import_kw == values['growatt_peak_import_limit']:
            import_kw = None
        if system._export_limit_curtailed or export_kw == values['growatt_export_limit_value']:
            export_kw = None
        if import_kw is not None or export_kw is not None:
            controller._cm10_command('set_peak_limits', {'import_kw': import_kw, 'export_kw': export_kw})
        # Persist only after acknowledged writes. During curtailment the selected
        # export limit is stored for release, without releasing the zero cap.
        store = bess_controller.settings_store
        section = {**store.get_section('battery'), **updates}
        store.save_section('battery', section)
    return {key: section[canonical] for key, canonical in keys.items() if canonical in section}

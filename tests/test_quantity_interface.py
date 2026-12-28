"""Tests for the public, read-only physical quantity interface contract."""

import json

import pytest

from navifield.quantity_interface import check_interface


def _endpoint(**changes):
    return {
        "quantity_id": "species_mass_fraction",
        "definition": "Mass of species X divided by total solution mass in the specified cell.",
        "dimension": {},
        "unit": "1",
        "rank": "scalar",
        "basis": "cell_average:mesh-rev-2",
        "frame": "not_applicable",
        "region": "demo-mesh-rev-2:cell-set-sample",
        "orientation": "not_applicable",
        "reference": "not_applicable",
        "time": "steady",
        "operating_state": {"case": "mixture-calibration", "revision": 2},
        "source": "producer-manual.pdf#page=9",
        **changes,
    }


def _request(producer=None, consumer=None):
    return {
        "producer": _endpoint(**(producer or {})),
        "consumer": _endpoint(source="consumer-manual.pdf#page=12") | (consumer or {}),
    }


def _check(request, status, field=None, code=None):
    result = check_interface(json.loads(json.dumps(request)))
    assert result["status"] == status
    assert result["path_ready"] is (status in {"direct", "conversion_required"})
    if field is not None:
        assert any(row["field"] == field and (code is None or row["code"] == code)
                   for row in result["reasons"]), result
    return result


def _conversion(method, source_value, target_value, **prerequisites):
    return {"method": method, "from": source_value, "to": target_value,
            "evidence": "interface-spec.pdf#page=3", **prerequisites}


def test_exact_metadata_match_is_direct_and_preserves_original_request():
    request = _request(consumer={"rank": 0, "dimension": "dimensionless"})
    before = json.dumps(request, ensure_ascii=False)
    result = check_interface(request)
    assert result["status"] == "direct"
    assert result["label_zh"] == "可直接传递"
    assert result["conversions"] == []
    assert result["reasons"] == [{
        "field": "interface", "code": "metadata_match", "outcome": "direct",
        "message": "两端已声明的物理条件一致。", "required_fields": [],
    }]
    assert json.dumps(request, ensure_ascii=False) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity_id", "species_mole_fraction"),
        ("definition", "Mass of species X per unit mass of solvent."),
        ("region", "demo-mesh-rev-2:other-cell-set"),
        ("basis", "cell_center:mesh-rev-2"),
        ("reference", "difference_from_initial_solution"),
        ("time", {"kind": "instant", "statistic": "instantaneous", "clock": "trigger-1", "at_s": 0.5}),
        ("operating_state", {"case": "mixture-calibration", "revision": 3}),
    ],
)
def test_equal_units_do_not_override_different_physical_definitions_or_conditions(field, value):
    result = _check(_request(consumer={field: value}), "incompatible", field, "field_mismatch")
    assert result["label_zh"] == "不兼容"


@pytest.mark.parametrize(
    ("dimension", "unit"),
    [("mass", "kg"), ({"kg": 1, "m": -1, "s": -2}, "Pa"), ("length", "mm")],
)
def test_dimension_conflict_blocks_conversion(dimension, unit):
    _check(_request(consumer={"dimension": dimension, "unit": unit}), "incompatible", "dimension")


def test_unit_is_checked_against_the_declared_dimension_on_each_endpoint():
    _check(_request(producer={"unit": "mm"}), "incompatible", "producer.unit", "unit_dimension_conflict")


@pytest.mark.parametrize("placeholder", [None, "unknown", "N/A", "未说明", ""])
def test_unknown_or_inapplicable_region_cannot_authorize_direct_transfer(placeholder):
    result = _check(_request(consumer={"region": placeholder}), "insufficient_information", "consumer.region")
    assert result["required_fields"] == ["consumer.region"]
    assert result["label_zh"] == "资料不足"


def test_time_series_and_provenance_need_identifiers():
    producer = {"time": {"kind": "history", "statistic": "instantaneous"}, "source": None}
    result = _check(_request(producer), "insufficient_information", "producer.time", "incomplete_time_definition")
    assert result["required_fields"] == ["producer.time.clock", "producer.time.window_s", "producer.source"]


@pytest.mark.parametrize("time", [
    "瞬态", "未披露", "varies during the fill", "按每批实际情况变化", "sampled irregularly after startup",
    ["steady"], {"kind": "undisclosed"}, {"kind": "steady", "statistic": "mean"},
    {"kind": "history", "statistic": "instantaneous", "clock": "startup"},
    {"kind": "summary", "statistic": "未记录", "clock": "valve-opening", "window_s": [1, 4]},
    {"kind": "instant", "statistic": "instantaneous", "clock": "not_recorded", "at_s": 2.5},
    {"kind": "instant", "statistic": "mean", "clock": "valve-opening", "at_s": 2.5},
    "frequency_grid:not disclosed", {"kind": "frequency_grid", "grid_id": "未指定"},
    {"kind": "frequency_grid", "grid_id": "band-rev4", "statistic": "undisclosed"},
])
def test_same_unresolved_time_descriptions_never_establish_alignment(time):
    result = _check(_request({"time": time}, {"time": time}),
                    "insufficient_information", "producer.time", "incomplete_time_definition")
    assert any(field.startswith("consumer.time.") for field in result["required_fields"])
    assert result["conversions"] == []


@pytest.mark.parametrize("time", [
    "steady", {"kind": "steady"},
    {"kind": "instant", "statistic": "instantaneous", "clock": "ignition-trigger", "at_s": 0.8},
    {"kind": "history", "statistic": "instantaneous", "clock": "采集启动", "window_s": [0, 8]},
    {"kind": "summary", "statistic": "cycle-weighted-mean", "clock": "cycle-clock", "window_s": [1, 3]},
    "frequency_grid:grid-rev3", {"kind": "frequency_grid", "grid_id": "grid-rev3"},
])
def test_defined_time_and_frequency_coordinates_still_pass(time):
    _check(_request({"time": time}, {"time": time}), "direct")


def test_temporally_independent_material_property_allows_not_applicable():
    both = {"basis": "material_property", "time": "not_applicable"}
    _check(_request(both, both), "direct")


def test_vector_orientation_and_frame_require_applicable_metadata():
    both = {"rank": "vector"}
    result = _check(_request(both, both), "insufficient_information")
    assert result["required_fields"] == [
        "producer.frame", "producer.orientation", "consumer.frame", "consumer.orientation"
    ]


def test_pressure_has_a_datum_even_if_units_and_field_names_match():
    both = {"quantity_id": "localPressure", "definition": "Local thermodynamic pressure.", "unit": "Pa",
            "dimension": "pressure"}
    result = _check(_request(both, both), "insufficient_information")
    assert result["required_fields"] == ["producer.reference", "consumer.reference"]


def test_missing_endpoint_has_independent_reason():
    result = _check({"producer": _endpoint()}, "insufficient_information", "consumer", "missing_endpoint")
    assert result["required_fields"] == ["consumer"]


def test_si_conversion_is_defined_in_output():
    result = _check(_request(consumer={"unit": "%"}), "conversion_required", "unit", "unit_conversion")
    assert result["label_zh"] == "需明确转换"
    assert result["conversions"] == [{
        "field": "unit", "method": "affine", "from": "1", "to": "%", "factor": 100, "offset": 0,
    }]


def test_absolute_temperature_has_an_affine_conversion():
    both = {"quantity_id": "fluid_temperature", "definition": "Local thermodynamic temperature.",
            "dimension": "temperature", "reference": "thermodynamic_absolute"}
    result = _check(_request(both | {"unit": "°C"}, both | {"unit": "K"}),
                    "conversion_required", "unit", "unit_conversion")
    assert result["conversions"][0]["offset"] == pytest.approx(273.15)


def test_interval_temperature_uses_no_offset():
    both = {"quantity_id": "temperature_difference", "definition": "Outlet temperature minus inlet temperature.",
            "dimension": "temperature_difference"}
    result = _check(_request(both | {"unit": "delta_degF"}, both | {"unit": "delta_K"}),
                    "conversion_required", "unit", "unit_conversion")
    assert result["conversions"][0]["factor"] == pytest.approx(5 / 9)
    assert result["conversions"][0]["offset"] == 0


@pytest.mark.parametrize(("quantity_id", "definition", "metadata", "unit"), [
    ("temperature_rise_in_rotor", "Difference between the last and first rotor readings.", {}, "degC"),
    ("热端与冷端读数", "两端温度之差，以高温端减去低温端。", {}, "°C"),
    ("sample_readout_b", "Peak temperature minus the pre-shot temperature.", {}, "degF"),
    ("measured_A_minus_B", "Subtract the baseline reading from the live reading.",
     {"temperature_kind": "difference"}, "°F"),
    ("value_at_interface", "温度探头表格中两列记录的差值。", {"dimension": "temperature_difference"}, "degC"),
])
def test_temperature_difference_rejects_absolute_unit_even_when_both_endpoints_agree(
    quantity_id, definition, metadata, unit
):
    both = {"quantity_id": quantity_id, "definition": definition, "dimension": "temperature",
            "reference": "same measurement baseline"} | metadata
    for other_unit in ("K", unit):
        result = _check(_request(both | {"unit": unit}, both | {"unit": other_unit}),
                        "incompatible", "producer.unit", "temperature_kind_unit_conflict")
        assert result["conversions"] == []
        assert "producer.unit" in result["required_fields"]


def test_fahrenheit_interval_scales_without_offset_with_kelvin_consumer():
    both = {"quantity_id": "temperature_variation", "temperature_kind": "difference",
            "definition": "两次现场记录的数值相减。", "dimension": {"K": 1},
            "reference": "same instrument baseline"}
    result = _check(_request(both | {"unit": "delta_degF"}, both | {"unit": "K"}),
                    "conversion_required")
    assert result["conversions"][0]["factor"] == pytest.approx(5 / 9)
    assert result["conversions"][0]["offset"] == 0


_INTERVAL_METADATA = {"quantity_id": "thermal_channel", "temperature_kind": "difference",
                      "definition": "Channel value in the instrument table.", "dimension": {"K": 1},
                      "reference": "same instrument baseline"}


@pytest.mark.parametrize(("source_unit", "target_unit"), [
    ("delta_degC", "K"), ("K", "∆°C"), ("Δ°C", "delta_K"),
    ("delta_K", "K"), ("K", "delta_K"), ("δ K", "delta_degC"),
])
def test_temperature_interval_identity_needs_no_numeric_conversion(source_unit, target_unit):
    result = _check(_request(_INTERVAL_METADATA | {"unit": source_unit},
                             _INTERVAL_METADATA | {"unit": target_unit}),
                    "direct", "interface", "metadata_match")
    assert result["conversions"] == []


@pytest.mark.parametrize(("override", "status", "field"), [
    ({"reference": "independent baseline"}, "incompatible", "reference"),
    ({"region": "another probe"}, "incompatible", "region"),
    ({"time": None}, "insufficient_information", "consumer.time"),
    ({"unit": "K*rad"}, "insufficient_information", "unit"),
])
def test_temperature_unit_identity_does_not_bypass_other_requirements(override, status, field):
    result = _check(_request(_INTERVAL_METADATA | {"unit": "delta_degC"},
                             _INTERVAL_METADATA | {"unit": "K"} | override), status, field)
    assert result["conversions"] == []


def test_bare_kelvin_without_established_kind_does_not_pass_interval_identity():
    consumer = {name: value for name, value in _INTERVAL_METADATA.items() if name != "temperature_kind"}
    result = _check(_request(_INTERVAL_METADATA | {"unit": "delta_degC"}, consumer | {"unit": "K"}),
                    "insufficient_information", "unit", "temperature_kind_missing")
    assert result["required_fields"] == ["consumer.temperature_kind"]


@pytest.mark.parametrize(("alias", "canonical", "factor"), [
    ("Δ°C", "delta_degC", 1), ("δ ° F", "delta_degF", 5 / 9),
    ("Δ℃", "delta_degC", 1), ("Δ℉", "delta_degF", 5 / 9), ("ΔK", "delta_K", 1),
    ("∆°F", "delta_degF", 5 / 9), ("∆℃", "delta_degC", 1), ("∆K", "delta_K", 1),
])
def test_unicode_interval_units_use_existing_interval_semantics(alias, canonical, factor):
    info = {"quantity_id": "sensor_change", "definition": "Change in temperature from the first reading.",
            "dimension": "temperature", "reference": "same measurement baseline"}
    _check(_request(info | {"unit": alias}, info | {"unit": canonical}), "direct")
    result = _check(_request(info | {"unit": alias}, info | {"unit": "K"}),
                    "direct" if factor == 1 else "conversion_required")
    if factor == 1:
        assert result["conversions"] == []
    else:
        assert result["conversions"][0]["factor"] == pytest.approx(factor)
        assert result["conversions"][0]["offset"] == 0
    absolute = info | {"quantity_id": "sensor_reading", "definition": "Absolute temperature at the sensor.",
                       "temperature_kind": "absolute"}
    _check(_request(absolute | {"unit": alias}, absolute | {"unit": "K"}), "incompatible")


@pytest.mark.parametrize("unit", ["∆C", "∆°K", "m/∆°F"])
def test_increment_glyph_does_not_guess_an_unrecognized_interval_unit(unit):
    info = {"quantity_id": "probe_difference", "definition": "Difference in two temperature readings.",
            "dimension": "temperature", "reference": "probe baseline"}
    _check(_request(info | {"unit": unit}, info | {"unit": "delta_K"}),
           "insufficient_information", "producer.unit")


def test_increment_glyph_in_definition_conflicts_with_absolute_unit():
    info = {"quantity_id": "column_2", "definition": "Report ∆T from the initial scan.",
            "dimension": "temperature", "reference": "scan baseline"}
    _check(_request(info | {"unit": "degC"}, info | {"unit": "K"}),
           "incompatible", "producer.unit", "temperature_kind_unit_conflict")


def test_explicit_absolute_temperature_preserves_affine_conversion_without_language_inference():
    both = {"quantity_id": "thermal_probe", "temperature_kind": "absolute",
            "definition": "采集点探头读数。", "dimension": {"K": 1}, "reference": "probe temperature scale"}
    result = _check(_request(both | {"unit": "degC"}, both | {"unit": "K"}), "conversion_required")
    assert result["conversions"][0]["offset"] == pytest.approx(273.15)


def test_absolute_units_alone_cannot_authorize_a_temperature_offset():
    both = {"quantity_id": "probe_value", "definition": "Reading stored in channel B.",
            "dimension": "temperature", "reference": "probe temperature scale"}
    result = _check(_request(both | {"unit": "degC"}, both | {"unit": "K"}),
                    "insufficient_information", "producer.temperature_kind", "temperature_kind_missing")
    assert result["required_fields"] == ["producer.temperature_kind"]
    assert result["conversions"] == []


def test_kelvin_does_not_make_absolute_temperature_and_difference_interchangeable():
    both = {"quantity_id": "temp_readback", "definition": "Value from the thermal channel.",
            "dimension": "temperature", "unit": "K", "reference": "shared table"}
    result = _check(_request(both | {"temperature_kind": "absolute"}, both | {"temperature_kind": "difference"}),
                    "incompatible", "unit", "temperature_kind_mismatch")
    assert result["conversions"] == []


def test_resistance_alias_keeps_the_unit_dimension_and_prefix():
    both = {"quantity_id": "resistance", "definition": "Terminal voltage per unit current.",
            "dimension": {"kg": 1, "m": 2, "s": -3, "A": -2}}
    _check(_request(both | {"unit": "ohm"}, both | {"unit": "Ω"}), "direct")
    result = _check(_request(both | {"unit": "mohm"}, both | {"unit": "V/A"}), "conversion_required")
    assert result["conversions"][0]["factor"] == pytest.approx(0.001)


def test_si_compound_normalization_keeps_an_equivalent_flux_direct():
    both = {"quantity_id": "heat_flux_magnitude", "definition": "Magnitude of the heat flux at each cell.",
            "dimension": "heat_flux"}
    _check(_request(both | {"unit": "W/m²"}, both | {"unit": "kg s^-3"}), "direct")


def test_phase_qualified_units_preserve_cycles_and_radians():
    both = {"quantity_id": "rotation_rate", "definition": "Rate of rotation of the same shaft.",
            "dimension": "angular_velocity"}
    cycles = _check(_request(both | {"unit": "rpm"}, both | {"unit": "Hz"}), "conversion_required", "unit")
    assert cycles["conversions"][0]["factor"] == pytest.approx(1 / 60)
    radians = _check(_request(both | {"unit": "rpm"}, both | {"unit": "rad/s"}), "conversion_required", "unit")
    assert radians["conversions"][0]["factor"] == pytest.approx(2 * 3.141592653589793 / 60)
    _check(_request(both | {"unit": "Hz"}, both | {"unit": "s^-1"}),
           "insufficient_information", "unit", "phase_convention_missing")


def test_unrecognized_unit_does_not_pass_on_equal_symbols():
    both = {"unit": "uncalibrated_sensor_count"}
    _check(_request(both, both), "insufficient_information", "producer.unit")


def test_sign_conversion_requires_opposite_direction_and_evidence():
    request = _request({"orientation": "outward", "frame": "anchored_xyz"},
                       {"orientation": "inward", "frame": "anchored_xyz"})
    request["conversion"] = {"orientation": _conversion("sign", "outward", "inward",
                                                         factor=-1, relationship="opposite")}
    result = _check(request, "conversion_required", "orientation", "explicit_conversion")
    assert result["conversions"][0]["factor"] == -1
    del request["conversion"]["orientation"]["relationship"]
    result = _check(request, "insufficient_information", "orientation", "incomplete_conversion")
    assert result["required_fields"] == ["conversion.orientation.relationship"]


def test_reference_offset_has_scope_value_unit_and_evidence():
    both = {"quantity_id": "local_pressure", "definition": "Local thermodynamic pressure.",
            "unit": "Pa", "dimension": "pressure"}
    request = _request(both | {"reference": "gauge:lab-barometer"}, both | {"reference": "absolute:vacuum"})
    offset = _conversion("offset", "gauge:lab-barometer", "absolute:vacuum",
                         offset=97010, unit="Pa", scope="constant_over_interface")
    request["conversion"] = {"reference": offset}
    _check(request, "conversion_required", "reference", "explicit_conversion")
    del offset["offset"]
    assert _check(request, "insufficient_information")["required_fields"] == ["conversion.reference.offset"]
    offset.update(offset=97010, unit="K")
    _check(request, "incompatible", "reference", "conversion_prerequisite_conflict")


def test_explicit_mapping_requires_exact_endpoints_and_target_coverage():
    source, target = "producer-mesh:shared_patch", "consumer-mesh:patch_b"
    request = _request({"region": source}, {"region": target})
    mapping = _conversion("mapping", source, target, mapping="correspondence.csv#mapping-1",
                          relationship="same_physical_region", coverage="complete")
    request["conversion"] = {"region": mapping}
    _check(request, "conversion_required", "region", "explicit_conversion")
    mapping["coverage"] = "partial"
    result = _check(request, "insufficient_information", "region", "incomplete_conversion")
    assert result["required_fields"] == ["conversion.region.coverage"]
    mapping["to"] = "consumer-mesh:patch_c"
    _check(request, "incompatible", "region", "conversion_endpoints_conflict")


def test_history_reduction_checks_the_exact_time_window_and_statistic():
    history = {"kind": "history", "statistic": "instantaneous", "clock": "trigger", "window_s": [0, 2]}
    summary = {"kind": "summary", "statistic": "rms", "clock": "trigger", "window_s": [0.5, 1.5]}
    request = _request({"time": history}, {"time": summary})
    request["conversion"] = {"time": _conversion("reduction", history, summary, operation="rms",
                                                  coverage="complete", sampling_rule="uniform_10_samples_per_s")}
    _check(request, "conversion_required", "time", "explicit_conversion")
    summary["window_s"] = [1.5, 3]
    _check(request, "incompatible", "time", "conversion_prerequisite_conflict")


def test_time_reduction_cannot_reconstruct_history_from_summary():
    history = {"kind": "history", "statistic": "instantaneous", "clock": "trigger", "window_s": [0, 2]}
    summary = {"kind": "summary", "statistic": "mean", "clock": "trigger", "window_s": [0, 2]}
    request = _request({"time": summary}, {"time": history})
    request["conversion"] = {"time": _conversion("reduction", summary, history, operation="invert_mean",
                                                  coverage="complete", sampling_rule="assumed")}
    _check(request, "incompatible", "time", "conversion_prerequisite_conflict")


def test_frame_rotation_is_checked_for_oriented_vectors():
    both = {"rank": "vector", "orientation": "components"}
    request = _request(both | {"frame": "left_local"}, both | {"frame": "right_local"})
    rotation = _conversion("rotation", "left_local", "right_local", matrix=[[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    request["conversion"] = {"frame": rotation}
    _check(request, "conversion_required", "frame", "explicit_conversion")
    rotation["matrix"] = [[1, 0, 0], [0, 1, 0], [0, 0, -1]]
    _check(request, "insufficient_information", "frame", "incomplete_conversion")


def test_conversion_cannot_turn_different_quantities_into_same_quantity():
    request = _request(consumer={"quantity_id": "number_fraction", "unit": "%"})
    result = _check(request, "incompatible", "quantity_id", "field_mismatch")
    assert result["conversions"][0]["field"] == "unit"
    request["conversion"] = {"quantity_id": _conversion("alias", "species_mass_fraction", "number_fraction")}
    _check(request, "incompatible", "conversion.quantity_id", "unsupported_conversion_field")


def test_explicit_conversion_cannot_change_equal_scope_or_run_method():
    request = _request()
    region = request["producer"]["region"]
    request["conversion"] = {"region": _conversion("mapping", region, region, mapping="another-mesh.csv")}
    _check(request, "incompatible", "region", "unexpected_conversion")
    request["consumer"]["region"] = "another-mesh"
    request["conversion"]["region"]["method"] = "shell"
    _check(request, "incompatible", "region", "unsupported_conversion_method")


def _quantity(quantity_id, dimension, unit, **metadata):
    return _endpoint(quantity_id=quantity_id, definition=f"Declared {quantity_id} as measured in this scope.",
                     dimension=dimension, unit=unit, **metadata)


def _derive(producer, consumer, relation, **companions):
    return {
        "producer": producer,
        "consumer": consumer,
        "derivation": {"relation": relation, "companions": companions, "evidence": "dataset-method.md#relation"},
    }


def test_viscosity_uses_density_measured_for_the_same_case_and_temperature():
    kinematic = _quantity("kinematic_viscosity", "kinematic_viscosity", "mm^2/s")
    dynamic = _quantity("dynamic_viscosity", "dynamic_viscosity", "Pa*s")
    density = _quantity("mass_density", "density", "kg/m^3")
    request = _derive(kinematic, dynamic, "kinematic_to_dynamic_viscosity", density=density)
    result = _check(request, "conversion_required", "quantity_id", "physical_derivation")
    assert result["conversions"][0]["operands"]["density"]["source"] == density["source"]

    del request["derivation"]["companions"]["density"]
    result = _check(request, "insufficient_information", "derivation.companions.density")
    assert result["required_fields"] == ["derivation.companions.density"]
    assert not result["conversions"]

    request["derivation"]["companions"]["density"] = density | {"operating_state": "different-temperature"}
    _check(request, "incompatible", "derivation.companions.density.operating_state", "derivation_conflict")


def test_density_with_the_same_units_and_distinct_semantics_is_incompatible():
    kinematic = _quantity("kinematic_viscosity", "kinematic_viscosity", "m^2/s")
    dynamic = _quantity("dynamic_viscosity", "dynamic_viscosity", "Pa*s")
    density = _quantity("partial_species_mass_density", "density", "kg/m^3")
    request = _derive(kinematic, dynamic, "kinematic_to_dynamic_viscosity", density=density)
    _check(request, "incompatible", "derivation.companions.density.quantity_id", "derivation_conflict")


def test_head_derivation_checks_both_references_and_keeps_the_formula():
    datum = "vertical-datum:survey-2"
    absolute = "absolute:vacuum"
    head = _quantity("piezometric_head", "length", "m", reference=datum)
    pressure = _quantity("absolute_static_pressure", "pressure", "kPa", reference=absolute)
    elevation = _quantity("elevation", "length", "cm", reference=datum)
    density = _quantity("mass_density", "density", "kg/m^3")
    gravity = _quantity("gravitational_acceleration", "acceleration", "m/s^2", value=9.81)
    atmospheric = _quantity("atmospheric_pressure", "pressure", "hPa", reference=absolute)
    request = _derive(
        head, pressure, "piezometric_head_to_absolute_pressure",
        elevation=elevation, density=density, gravity=gravity, atmospheric_pressure=atmospheric,
    )
    result = _check(request, "conversion_required", "quantity_id", "physical_derivation")
    assert "(producer - elevation)" in result["conversions"][0]["expression"]
    elevation["reference"] = "vertical-datum:survey-1"
    _check(request, "incompatible", "derivation.companions.elevation.reference", "derivation_conflict")
    elevation["reference"] = datum
    pressure["reference"] = "gauge:ambient"
    _check(request, "incompatible", "consumer.reference", "derivation_conflict")


def test_voltage_phasor_conversion_has_denominator_evidence_and_frequency_grid():
    frequency = {"kind": "frequency_grid", "grid_id": "impedance-test-grid-r2"}
    phase = "phasor-reference:channel-a"
    calibration = "gain-normalization:baseline-a"
    output = _quantity("voltage_phasor", "voltage", "mV", time=frequency, reference=phase)
    normalized = _quantity("normalized_voltage_amplitude_db", "dimensionless", "dB",
                           time=frequency, reference=calibration)
    excitation = _quantity("input_voltage_phasor", "voltage", "V", time=frequency, reference=phase,
                           region="fixture:excitation-port", nonzero=True)
    reference = _quantity("reference_transfer_amplitude", "dimensionless", "1", time=frequency,
                          reference=calibration, value=0.2)
    request = _derive(output, normalized, "voltage_phasor_to_normalized_db",
                      input_voltage=excitation, reference_amplitude=reference)
    result = _check(request, "insufficient_information", "derivation.input_region")
    assert result["required_fields"] == ["derivation.input_region"]
    request["derivation"]["input_region"] = excitation["region"]
    result = _check(request, "conversion_required", "quantity_id", "physical_derivation")
    assert "20 * log10" in result["conversions"][0]["expression"]
    del excitation["nonzero"]
    _check(request, "insufficient_information", "derivation.companions.input_voltage.nonzero")
    excitation["nonzero"] = True
    reference["value"] = 0
    _check(request, "incompatible", "derivation.companions.reference_amplitude.nonzero")
    reference["value"] = 0.2
    excitation["time"] = frequency | {"grid_id": "different-frequency-grid"}
    _check(request, "incompatible", "derivation.companions.input_voltage.time")


def test_unit_identity_or_arbitrary_expression_cannot_override_physical_relation():
    request = _request()
    request["derivation"] = {"relation": "identity", "expression": "consumer = arbitrary(producer)"}
    _check(request, "incompatible", "derivation.relation", "derivation_conflict")
    request["derivation"]["relation"] = ["unknown", "not_a_relation"]
    _check(request, "insufficient_information", "derivation.relation", "derivation_missing_input")
    request = _derive(_quantity("kinematic_viscosity", "kinematic_viscosity", "m^2/s"),
                      _quantity("dynamic_viscosity", "dynamic_viscosity", "Pa*s"),
                      "kinematic_to_dynamic_viscosity", density=_quantity("mass_density", "density", "kg/m^3"))
    request["derivation"]["expression"] = "consumer = producer"
    _check(request, "incompatible", "derivation.expression", "derivation_conflict")


@pytest.mark.parametrize(
    ("rate", "rate_dimension", "rate_unit", "total", "total_dimension", "total_unit"),
    [
        ("mass_flow_rate", "mass_flow_rate", "g/s", "net_transferred_mass", "mass", "kg"),
        ("electric_current", "electric_current", "mA", "net_transferred_charge", "electric_charge", "C"),
    ],
)
def test_time_integral_needs_operand_definition_and_target_window(
    rate, rate_dimension, rate_unit, total, total_dimension, total_unit,
):
    history = {"kind": "history", "statistic": "instantaneous", "window_s": [0, 10], "clock": "pulse-on"}
    integrated = {"kind": "summary", "statistic": "time_integral", "window_s": [2, 7], "clock": "pulse-on"}
    request = _derive(_quantity(rate, rate_dimension, rate_unit, time=history),
                      _quantity(total, total_dimension, total_unit, time=integrated), "time_integral")
    request["derivation"].update(quadrature="trapezoid", sampling="record.csv#aligned_timestamps", coverage="complete")
    result = _check(request, "conversion_required", "quantity_id", "physical_derivation")
    assert result["conversions"][0]["quadrature"] == "trapezoid"
    del request["derivation"]["sampling"]
    assert _check(request, "insufficient_information")["required_fields"] == ["derivation.sampling"]
    integrated["window_s"] = [2, 11]
    _check(request, "incompatible", "consumer.time.window_s")
    integrated["window_s"] = [2, 7]
    request["consumer"]["quantity_id"] = "final_quantity_at_the_end_of_timing"
    _check(request, "incompatible", "consumer.quantity_id")
_BINDING_FIELDS = ("quantity_id", "definition", "dimension", "unit", "rank", "reference")
_SCOPE_FIELDS = ("basis", "region", "time", "operating_state")
_LAW_EVIDENCE = {"source": "instrument-method.pdf", "locator": "p. 4, equation 2"}


def _declared(producer, consumer, expression, *, requires=None, **companions):
    endpoints = {"producer": producer, "consumer": consumer, **companions}
    return {
        "producer": producer,
        "consumer": consumer,
        "derivation": {
            "relation": "declared",
            "law": {"id": "instrument_equation", "statement": "The instrument relates the declared quantities.",
                    "application": "Use the synchronized calibration samples under this operating state.",
                    "scope": {key: producer[key] for key in _SCOPE_FIELDS}, "requires": requires or {}},
            "evidence": _LAW_EVIDENCE.copy(),
            "bindings": {name: {key: endpoint[key] for key in _BINDING_FIELDS}
                         for name, endpoint in endpoints.items()},
            "companions": companions,
            "expression": expression,
        },
    }


def _op(name, *args, **data):
    return {"op": name, "args": list(args), **data}


@pytest.mark.parametrize(("operation", "companion_kind", "correct_kind"), [
    ("sub", "absolute", "difference"), ("add", "difference", "absolute"),
    ("sub", "difference", "absolute"),
])
def test_declared_temperature_addition_and_subtraction_preserve_quantity_kind(operation, companion_kind, correct_kind):
    scale = {"absolute": "K", "difference": "delta_K"}
    source = _quantity("probe_reading_a", "temperature", "degC", temperature_kind="absolute", reference="lab scale")
    companion = _quantity("probe_reading_b", "temperature", scale[companion_kind],
                          temperature_kind=companion_kind, reference="lab scale")
    for kind in ("difference", "absolute"):
        target = _quantity("probe_readout", "temperature", scale[kind],
                           temperature_kind=kind, reference="lab scale")
        request = _declared(source, target, _op(operation, "producer", "reading"), reading=companion)
        if kind == correct_kind:
            _check(request, "conversion_required", "quantity_id", "declared_physical_derivation")
        else:
            result = _check(request, "incompatible", "consumer.temperature_kind", "derivation_conflict")
            assert result["conversions"] == []


def test_declared_affine_operand_also_needs_a_defined_temperature_kind():
    source = _quantity("raw_probe_value", "temperature", "degC", reference="same sensor baseline")
    target = _quantity("corrected_probe_value", "temperature", "K", temperature_kind="absolute",
                       reference="same sensor baseline")
    companion = _quantity("instrument_correction", "temperature", "delta_K",
                          reference="same sensor baseline")
    request = _declared(source, target, _op("add", "producer", "bias"), bias=companion)
    result = _check(request, "insufficient_information", "producer.temperature_kind", "temperature_kind_missing")
    assert result["conversions"] == []


def _temperature_reading(name, kind):
    unit = "K" if kind != "difference" else "delta_K"
    metadata = {"temperature_kind": kind} if kind is not None else {}
    return _quantity(name, "temperature", unit, reference="probe calibration", **metadata)


@pytest.mark.parametrize("expression", [
    _op("mul", 2, _op("sub", "producer", "second")),
    _op("div", _op("sub", "producer", "second"), -2),
    _op("sqrt", _op("pow", _op("sub", "producer", "second"), exponent=2,
                    guarantees={"nonnegative": _LAW_EVIDENCE})),
])
def test_declared_composition_keeps_origin_independent_temperature_difference(expression):
    source, second = (_temperature_reading(name, "absolute") for name in ("probe_a", "probe_b"))
    for kind, status in (("difference", "conversion_required"), ("absolute", "incompatible"),
                         (None, "insufficient_information")):
        request = _declared(source, _temperature_reading("derived_output", kind), expression, second=second)
        result = _check(request, status, "quantity_id" if status == "conversion_required" else
                        "consumer.temperature_kind")
        if status != "conversion_required":
            assert not result["conversions"]


@pytest.mark.parametrize("expression", [
    _op("div", _op("add", "producer", "second"), 2),
    _op("add", _op("mul", {"value": 25, "unit": "%"}, "producer"), _op("mul", 0.75, "second")),
    _op("div", _op("add", _op("mul", 1, "producer"), _op("mul", 2, "second")),
        _op("add", 1, 2)),
])
def test_declared_normalized_temperature_weight_preserves_absolute_mean(expression):
    source, second = (_temperature_reading(name, "absolute") for name in ("probe_a", "probe_b"))
    _check(_declared(source, _temperature_reading("derived_output", "absolute"), expression, second=second),
           "conversion_required", "quantity_id")
    _check(_declared(source, _temperature_reading("derived_output", "difference"), expression, second=second),
           "incompatible", "consumer.temperature_kind")


def test_weighted_temperature_needs_a_proven_origin_response():
    source, second = (_temperature_reading(name, "absolute") for name in ("probe_a", "probe_b"))
    target = _temperature_reading("derived_output", "absolute")
    unnormalized = _op("add", _op("mul", 0.25, "producer"), _op("mul", 0.5, "second"))
    _check(_declared(source, target, unnormalized, second=second),
           "insufficient_information", "derivation.expression")

    unknown = _temperature_reading("probe_unclassified", None)
    _check(_declared(source, target, _op("add", "producer", "second"), second=unknown),
           "insufficient_information", "derivation.expression")


def test_temperature_created_by_unknown_law_is_not_assumed_origin_independent_in_sum():
    energy = _quantity("thermal_state_input", "energy", "J", reference="probe calibration")
    capacity = _quantity("thermal_capacity", {"kg": 1, "m": 2, "s": -2, "K": -1}, "J/K",
                         reference="probe calibration", value=2)
    offset = _temperature_reading("temperature_correction", "difference")
    target = _temperature_reading("derived_output", "absolute")
    law = _op("div", "producer", "capacity")
    _check(_declared(energy, target, law, capacity=capacity), "conversion_required")
    _check(_declared(energy, target, _op("add", law, "offset"), capacity=capacity, offset=offset),
           "insufficient_information", "derivation.expression")


def test_dimensionless_temperature_ratio_does_not_type_otherwise_derived_temperature():
    energy = _quantity("thermal_state_input", "energy", "J", reference="probe calibration")
    capacity = _quantity("thermal_capacity", {"kg": 1, "m": 2, "s": -2, "K": -1}, "J/K",
                         reference="probe calibration", value=2)
    numerator = _temperature_reading("ratio_numerator", "difference") | {"value": 2}
    denominator = _temperature_reading("ratio_denominator", "difference") | {"value": 3}
    target = _temperature_reading("derived_output", "absolute")
    ratio = _op("div", "numerator", "denominator")
    law = _op("div", "producer", _op("mul", "capacity", ratio))
    result = _check(_declared(energy, target, law, capacity=capacity, numerator=numerator, denominator=denominator),
                    "conversion_required")
    assert result["conversions"][0]["scientific_verification"] == "pending"


def test_compound_constant_divisor_cannot_claim_a_false_nonzero_condition():
    source, second = (_temperature_reading(name, "absolute") for name in ("probe_a", "probe_b"))
    divisor = _op("add", 1, -1, guarantees={"nonzero": _LAW_EVIDENCE})
    expression = _op("div", _op("sub", "producer", "second"), divisor)
    _check(_declared(source, _temperature_reading("derived_output", "difference"), expression, second=second),
           "incompatible", "derivation.expression.args.1.guarantees.nonzero")


def test_symbolic_scalar_can_scale_temperature_difference_without_reclassifying_it():
    source = _temperature_reading("probe_difference", "difference")
    scalar = _quantity("calibrated_gain", "dimensionless", "1", reference="probe calibration")
    expression = _op("mul", "producer", "gain")
    _check(_declared(source, _temperature_reading("derived_output", "difference"), expression, gain=scalar),
           "conversion_required")
    _check(_declared(source, _temperature_reading("derived_output", "absolute"), expression, gain=scalar),
           "incompatible", "consumer.temperature_kind")


def test_declared_wave_relation_binds_calibration_and_leaves_validation_pending():
    elapsed = _quantity("round_trip_delay", "time", "us")
    distance = _quantity("reflector_range", "length", "mm")
    speed = _quantity("calibrated_wave_speed", "velocity", "m/s", value=340)
    request = _declared(elapsed, distance, _op("div", _op("mul", "producer", "velocity"), 2), velocity=speed)
    result = _check(request, "conversion_required", "quantity_id", "declared_physical_derivation")
    conversion = result["conversions"][0]
    assert conversion["scientific_verification"] == "pending"
    assert conversion["operands"]["velocity"]["unit"] == "m/s"
    assert "value" not in conversion
    request["derivation"]["evidence"].pop("locator")
    _check(request, "insufficient_information", "derivation.evidence")
    request["derivation"]["bindings"]["producer"]["definition"] = "An unrelated definition"
    _check(request, "incompatible", "derivation.bindings.producer.definition")


def test_declared_illuminance_requires_range_and_an_angle():
    intensity = _quantity("ray_intensity", "luminous_intensity", "cd")
    illuminance = _quantity("receiver_illuminance", "illuminance", "lx")
    angle = _quantity("receiver_incidence", "angle", "rad")
    line_length = _quantity("ray_distance", "length", "m")
    expression = _op("div", _op("mul", "producer", _op("cos", "theta")), _op("pow", "r", exponent=2))
    request = _declared(intensity, illuminance, expression, requires={"r": ["positive"]}, theta=angle, r=line_length)
    del request["derivation"]["companions"]["r"]
    _check(request, "insufficient_information", "derivation.companions.r", "missing_endpoint")
    request["derivation"]["companions"]["r"] = line_length
    _check(request, "insufficient_information", "derivation.prerequisites.r.positive")
    request["derivation"]["prerequisites"] = {"r": {"positive": _LAW_EVIDENCE}}
    _check(request, "conversion_required")
    line_length["value"] = 0
    _check(request, "incompatible", "derivation.prerequisites.r.positive")
    del line_length["value"]
    angle["unit"] = request["derivation"]["bindings"]["theta"]["unit"] = "1"
    _check(request, "incompatible", "derivation.expression.args.0.args.1")


def test_declared_specific_heat_requires_positive_ramp_and_aligned_history():
    power = _quantity("absorbed_thermal_power", "power", "W")
    capacity = _quantity("mass_specific_heat_capacity", {"m": 2, "s": -2, "K": -1}, "J/(kg*K)")
    sample_mass = _quantity("calorimeter_sample_mass", "mass", "kg", value=2)
    ramp = _quantity("sample_temperature_ramp", {"K": 1, "s": -1}, "K/s")
    request = _declared(power, capacity, _op("div", "producer", _op("mul", "mass", "ramp")),
                        requires={"mass": ["positive"], "ramp": ["positive"]}, mass=sample_mass, ramp=ramp)
    request["derivation"]["prerequisites"] = {"ramp": {"positive": _LAW_EVIDENCE}}
    _check(request, "conversion_required")
    ramp["time"] = {"kind": "instant", "statistic": "instantaneous", "clock": "ramp", "at_s": 3}
    _check(request, "incompatible", "derivation.alignments.ramp.time")
    ramp["time"] = power["time"]
    sample_mass["operating_state"] = {"condition": "different-test"}
    _check(request, "incompatible", "derivation.alignments.mass.operating_state")


def test_declared_density_link_rejects_wrong_bindings_and_undocumented_region():
    flow = _quantity("local_volumetric_flow_rate", "volumetric_flow_rate", "L/min")
    mass_flow = _quantity("mass_flow_rate", "mass_flow_rate", "kg/s")
    density = _quantity("density_from_documented_eos", "density", "kg/m^3")
    request = _declared(flow, mass_flow, _op("mul", "producer", "rho"), rho=density)
    _check(request, "conversion_required")
    density["region"] = "elsewhere"
    _check(request, "incompatible", "derivation.alignments.rho.region")
    request["derivation"]["alignments"] = {"rho": {"region": {
        "method": "sample_correspondence", "from": flow["region"], "to": density["region"],
        "evidence": _LAW_EVIDENCE, "rationale": "The registered sample IDs describe the same metering section.",
    }}}
    _check(request, "conversion_required")
    request["derivation"]["alignments"]["rho"]["region"]["to"] = "third-region"
    _check(request, "incompatible", "derivation.alignments.rho.region")


def test_declared_reference_transform_requires_operands_and_exact_datum_alignment():
    source = _quantity("instrument_datum_height", "length", "m", reference="local datum")
    target = _quantity("survey_datum_height", "length", "m", reference="survey datum")
    offset = _quantity("signed_height_correction", "length", "m", reference="datum difference")
    request = _declared(source, target, _op("sub", "producer", "offset"), offset=offset)
    _check(request, "incompatible", "derivation.alignments.consumer.reference")
    request["derivation"]["alignments"] = {
        name: {"reference": {"method": method, "from": source["reference"], "to": endpoint["reference"],
                             "evidence": _LAW_EVIDENCE, "rationale": "Signed datum correction for the same row."}}
        for name, endpoint, method in (("consumer", target, "reference_transform"),
                                       ("offset", offset, "independent_reference"))
    }
    _check(request, "conversion_required")
    request["derivation"]["companions"]["offset"]["value"] = 0
    _check(request, "incompatible", "derivation.expression")


@pytest.mark.parametrize("expression", ["producer", _op("mul", "producer", 1), _op("pow", "producer", exponent=1)])
def test_declared_law_rejects_identity_disguised_as_derivation(expression):
    source = _quantity("nominal_activity", "dimensionless", "1")
    target = _quantity("distinct_activity_metric", "dimensionless", "1")
    _check(_declared(source, target, expression), "incompatible", "derivation.expression")


def test_declared_expression_is_bounded_and_rejects_unknown_operators():
    elapsed = _quantity("source_delay", "time", "s")
    target = _quantity("target_delay", "time", "s")
    too_deep = "producer"
    for _ in range(15):
        too_deep = _op("pow", too_deep, exponent=2)
    result = _check(_declared(elapsed, target, too_deep), "incompatible")
    assert any(row["field"].startswith("derivation.expression.args") for row in result["reasons"])
    _check(_declared(elapsed, target, _op("eval", "producer")), "incompatible", "derivation.expression.op")

CREATE TABLE board_instances (
  board_id INTEGER PRIMARY KEY,
  board_key TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (board_key <> ''),
  CHECK (TRIM(board_key) = board_key),
  CHECK (title <> ''),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'unknown'))
) STRICT;

CREATE TABLE board_photos (
  photo_id INTEGER PRIMARY KEY,
  board TEXT NOT NULL,
  side TEXT NOT NULL,
  view_name TEXT NOT NULL,
  source_artifact_id INTEGER NOT NULL UNIQUE,
  width_px INTEGER,
  height_px INTEGER,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (board IN ('main', 'cache')),
  CHECK (side IN ('front', 'back')),
  CHECK (view_name <> ''),
  CHECK (width_px IS NULL OR width_px > 0),
  CHECK (height_px IS NULL OR height_px > 0),
  UNIQUE (board, side, view_name),
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE board_understanding_details (
  understanding_id INTEGER PRIMARY KEY,
  purpose TEXT NOT NULL DEFAULT '',
  architecture_summary TEXT NOT NULL DEFAULT '',
  bus_domain_summary TEXT NOT NULL DEFAULT '',
  clocking_summary TEXT NOT NULL DEFAULT '',
  memory_cache_summary TEXT NOT NULL DEFAULT '',
  host_interface_summary TEXT NOT NULL DEFAULT '',
  reset_config_summary TEXT NOT NULL DEFAULT '',
  known_good_baseline TEXT NOT NULL DEFAULT '',
  current_diagnostic_summary TEXT NOT NULL DEFAULT '',
  simulation_scope TEXT NOT NULL DEFAULT '',
  open_questions TEXT NOT NULL DEFAULT '',

  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE bus_members (
  bus_member_id INTEGER PRIMARY KEY,
  bus_id INTEGER NOT NULL,
  net_id INTEGER NOT NULL,
  bit_index INTEGER,
  role TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',

  UNIQUE (bus_id, net_id),
  CHECK (bit_index IS NULL OR bit_index >= 0),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'uncertain')),
  FOREIGN KEY (bus_id) REFERENCES buses (bus_id) ON DELETE CASCADE,
  FOREIGN KEY (net_id) REFERENCES nets (net_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE buses (
  bus_id INTEGER PRIMARY KEY,
  canonical_name TEXT NOT NULL UNIQUE,
  bus_type TEXT NOT NULL DEFAULT 'parallel',
  domain TEXT NOT NULL DEFAULT '',
  width INTEGER,
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (canonical_name <> ''),
  CHECK (bus_type IN ('parallel', 'control_group', 'power_group', 'unknown')),
  CHECK (width IS NULL OR width > 0),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'uncertain'))
) STRICT;

CREATE TABLE component_photo_assignments (
  component_photo_assignment_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  confidence TEXT NOT NULL DEFAULT 'confirmed',
  source_kind TEXT NOT NULL DEFAULT 'carryforward',
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, photo_id),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (source_kind IN ('human', 'machine', 'carryforward', 'unknown')),
  CHECK (status IN ('active', 'deprecated', 'uncertain')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (photo_id) REFERENCES board_photos (photo_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_photo_pin1_positions (
  component_photo_pin1_position_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  x REAL NOT NULL,
  y REAL NOT NULL,
  anchor TEXT NOT NULL DEFAULT '',
  body_width_px REAL NOT NULL,
  body_height_px REAL NOT NULL,
  confidence TEXT NOT NULL DEFAULT 'unknown',
  source_kind TEXT NOT NULL DEFAULT 'unknown',
  derivation_method TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, photo_id),
  CHECK (x BETWEEN 0.0 AND 1.0),
  CHECK (y BETWEEN 0.0 AND 1.0),
  CHECK (body_width_px > 0.0),
  CHECK (body_height_px > 0.0),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (source_kind IN ('human', 'machine', 'carryforward', 'datasheet', 'schematic', 'unknown')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (photo_id) REFERENCES board_photos (photo_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_photo_pin_calibrations (
  component_photo_pin_calibration_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  footprint_view TEXT NOT NULL,
  package_family TEXT NOT NULL DEFAULT '',
  package_footprint TEXT NOT NULL DEFAULT '',
  projection_method TEXT NOT NULL DEFAULT '',
  reference_pin_number TEXT NOT NULL DEFAULT '',
  pin1_x REAL NOT NULL,
  pin1_y REAL NOT NULL,
  reference_x REAL NOT NULL,
  reference_y REAL NOT NULL,
  bbox_x1 REAL NOT NULL,
  bbox_y1 REAL NOT NULL,
  bbox_x2 REAL NOT NULL,
  bbox_y2 REAL NOT NULL,
  pin_ring_x1 REAL NOT NULL,
  pin_ring_y1 REAL NOT NULL,
  pin_ring_x2 REAL NOT NULL,
  pin_ring_y2 REAL NOT NULL,
  side_pin_counts_json TEXT NOT NULL DEFAULT '{}',
  pad_geometry_json TEXT NOT NULL DEFAULT '{}',
  confidence TEXT NOT NULL DEFAULT 'confirmed',
  source_kind TEXT NOT NULL DEFAULT 'human',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, photo_id, footprint_view, projection_method),
  CHECK (footprint_view IN ('component_side', 'solder_side', 'unknown')),
  CHECK (pin1_x BETWEEN 0.0 AND 1.0),
  CHECK (pin1_y BETWEEN 0.0 AND 1.0),
  CHECK (reference_x BETWEEN 0.0 AND 1.0),
  CHECK (reference_y BETWEEN 0.0 AND 1.0),
  CHECK (bbox_x1 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_y1 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_x2 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_y2 BETWEEN 0.0 AND 1.0),
  CHECK (pin_ring_x1 BETWEEN 0.0 AND 1.0),
  CHECK (pin_ring_y1 BETWEEN 0.0 AND 1.0),
  CHECK (pin_ring_x2 BETWEEN 0.0 AND 1.0),
  CHECK (pin_ring_y2 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_x1 < bbox_x2),
  CHECK (bbox_y1 < bbox_y2),
  CHECK (pin_ring_x1 < pin_ring_x2),
  CHECK (pin_ring_y1 < pin_ring_y2),
  CHECK (json_valid(side_pin_counts_json)),
  CHECK (json_valid(pad_geometry_json)),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (source_kind IN ('human', 'machine', 'derived', 'carryforward', 'unknown')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (photo_id) REFERENCES board_photos (photo_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_photo_pin_positions (
  component_photo_pin_position_id INTEGER PRIMARY KEY,
  component_pin_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  x REAL NOT NULL,
  y REAL NOT NULL,
  source_kind TEXT NOT NULL DEFAULT 'derived',
  confidence TEXT NOT NULL DEFAULT 'medium',
  derivation_method TEXT NOT NULL DEFAULT '',
  reference_pin_number TEXT NOT NULL DEFAULT '',
  reference_x REAL,
  reference_y REAL,
  footprint_view TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_pin_id, photo_id),
  CHECK (x BETWEEN 0.0 AND 1.0),
  CHECK (y BETWEEN 0.0 AND 1.0),
  CHECK (reference_x IS NULL OR reference_x BETWEEN 0.0 AND 1.0),
  CHECK (reference_y IS NULL OR reference_y BETWEEN 0.0 AND 1.0),
  CHECK (source_kind IN ('human', 'machine', 'derived', 'carryforward', 'unknown')),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  FOREIGN KEY (component_pin_id) REFERENCES component_pins (component_pin_id) ON DELETE CASCADE,
  FOREIGN KEY (photo_id) REFERENCES board_photos (photo_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_photo_positions (
  component_photo_position_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  x REAL NOT NULL,
  y REAL NOT NULL,
  bbox_x1 REAL,
  bbox_y1 REAL,
  bbox_x2 REAL,
  bbox_y2 REAL,
  confidence TEXT NOT NULL DEFAULT 'unknown',
  source_kind TEXT NOT NULL DEFAULT 'unknown',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, photo_id),
  CHECK (x BETWEEN 0.0 AND 1.0),
  CHECK (y BETWEEN 0.0 AND 1.0),
  CHECK (bbox_x1 IS NULL OR bbox_x1 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_y1 IS NULL OR bbox_y1 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_x2 IS NULL OR bbox_x2 BETWEEN 0.0 AND 1.0),
  CHECK (bbox_y2 IS NULL OR bbox_y2 BETWEEN 0.0 AND 1.0),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (source_kind IN ('human', 'machine', 'carryforward', 'unknown')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (photo_id) REFERENCES board_photos (photo_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_pin1_orientation (
  component_id INTEGER PRIMARY KEY,
  reference_photo_id INTEGER,
  horizontal_position TEXT NOT NULL DEFAULT 'unknown',
  vertical_position TEXT NOT NULL DEFAULT 'unknown',
  numbering_direction TEXT NOT NULL DEFAULT 'unknown',
  confidence TEXT NOT NULL DEFAULT 'unknown',
  source_kind TEXT NOT NULL DEFAULT 'unknown',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (horizontal_position IN ('left', 'center', 'right', 'unknown')),
  CHECK (vertical_position IN ('top', 'center', 'bottom', 'unknown')),
  CHECK (numbering_direction IN ('clockwise', 'counterclockwise', 'bidirectional', 'unknown')),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (source_kind IN ('human', 'machine', 'carryforward', 'datasheet', 'schematic', 'unknown')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (reference_photo_id) REFERENCES board_photos (photo_id) ON DELETE SET NULL
) STRICT;

CREATE TABLE component_pins (
  component_pin_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  pin_number TEXT NOT NULL,
  pin_label TEXT NOT NULL DEFAULT '',
  package_pin_name TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, pin_number),
  CHECK (pin_number <> ''),
  CHECK (TRIM(pin_number) = pin_number),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE component_schematic_positions (
  component_schematic_position_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  schematic_page_id INTEGER NOT NULL,
  occurrence_index INTEGER NOT NULL DEFAULT 1,
  x REAL,
  y REAL,
  bbox_x1 REAL,
  bbox_y1 REAL,
  bbox_x2 REAL,
  bbox_y2 REAL,
  source_kind TEXT NOT NULL DEFAULT 'unknown',
  confidence TEXT NOT NULL DEFAULT 'unknown',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (occurrence_index > 0),
  CHECK (source_kind IN ('machine', 'human', 'carryforward', 'unknown')),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  UNIQUE (component_id, schematic_page_id, occurrence_index),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (schematic_page_id) REFERENCES schematic_pages (schematic_page_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_socketing (
  component_id INTEGER PRIMARY KEY,
  socket_type TEXT NOT NULL,
  socket_mounting TEXT NOT NULL DEFAULT 'unknown',
  socket_pin_count INTEGER,
  source_kind TEXT NOT NULL DEFAULT 'human',
  confidence TEXT NOT NULL DEFAULT 'confirmed',
  source_artifact_id INTEGER,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (socket_type <> ''),
  CHECK (TRIM(socket_type) = socket_type),
  CHECK (socket_mounting IN ('through_hole', 'smd', 'mixed', 'unknown')),
  CHECK (socket_pin_count IS NULL OR socket_pin_count > 0),
  CHECK (source_kind IN ('human', 'footprint', 'carryforward', 'unknown')),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE component_supplier_parts (
  component_supplier_part_id INTEGER PRIMARY KEY,
  component_id INTEGER NOT NULL,
  supplier_id INTEGER NOT NULL,
  supplier_part_number TEXT NOT NULL,
  manufacturer_part_number TEXT NOT NULL DEFAULT '',
  product_url TEXT NOT NULL DEFAULT '',
  lifecycle_status TEXT NOT NULL DEFAULT 'unknown',
  fit_status TEXT NOT NULL DEFAULT 'candidate',
  is_preferred INTEGER NOT NULL DEFAULT 0,
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (component_id, supplier_id, supplier_part_number),
  CHECK (supplier_part_number <> ''),
  CHECK (TRIM(supplier_part_number) = supplier_part_number),
  CHECK (manufacturer_part_number = '' OR TRIM(manufacturer_part_number) = manufacturer_part_number),
  CHECK (product_url = '' OR TRIM(product_url) = product_url),
  CHECK (lifecycle_status IN ('active', 'obsolete', 'not_recommended', 'unknown')),
  CHECK (fit_status IN ('candidate', 'verified_fit', 'wrong_part', 'unavailable', 'unknown')),
  CHECK (is_preferred IN (0, 1)),
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (supplier_id) REFERENCES suppliers (supplier_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE component_type_datasheets (
  component_type_datasheet_id INTEGER PRIMARY KEY,
  component_type_id INTEGER NOT NULL,
  datasheet_id INTEGER NOT NULL,
  relationship TEXT NOT NULL DEFAULT 'primary',
  evidence_status TEXT NOT NULL DEFAULT 'imported',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (relationship IN ('primary', 'alternate', 'reference', 'candidate')),
  CHECK (evidence_status IN ('imported', 'machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (component_type_id, datasheet_id, relationship),
  FOREIGN KEY (component_type_id) REFERENCES component_types (component_type_id) ON DELETE CASCADE,
  FOREIGN KEY (datasheet_id) REFERENCES datasheets (datasheet_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE component_type_pin_label_aliases (
  component_type_pin_label_alias_id INTEGER PRIMARY KEY,
  component_type_pin_id INTEGER NOT NULL,
  alias_label TEXT NOT NULL,
  alias_scope TEXT NOT NULL DEFAULT 'schematic_symbol',
  source_detail TEXT NOT NULL DEFAULT '',
  evidence_status TEXT NOT NULL DEFAULT 'machine_candidate',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (alias_label <> ''),
  CHECK (TRIM(alias_label) = alias_label),
  CHECK (alias_scope IN ('schematic_symbol', 'common_logic_name', 'datasheet_alias')),
  CHECK (evidence_status IN ('machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (component_type_pin_id, alias_label),
  FOREIGN KEY (component_type_pin_id)
    REFERENCES component_type_pins (component_type_pin_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_type_pinouts (
  component_type_pinout_id INTEGER PRIMARY KEY,
  component_type_id INTEGER NOT NULL,
  package_id INTEGER NOT NULL,
  datasheet_id INTEGER,
  pin_count INTEGER,
  pinout_source TEXT NOT NULL DEFAULT 'datasheet',
  evidence_status TEXT NOT NULL DEFAULT 'not_started',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (pin_count IS NULL OR pin_count > 0),
  CHECK (pinout_source IN ('datasheet', 'kicad_symbol', 'librepcb_symbol', 'manual', 'unknown')),
  CHECK (evidence_status IN ('not_started', 'machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (component_type_id, package_id, datasheet_id),
  FOREIGN KEY (component_type_id) REFERENCES component_types (component_type_id) ON DELETE CASCADE,
  FOREIGN KEY (package_id) REFERENCES packages (package_id) ON DELETE RESTRICT,
  FOREIGN KEY (datasheet_id) REFERENCES datasheets (datasheet_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE component_type_pins (
  component_type_pin_id INTEGER PRIMARY KEY,
  component_type_pinout_id INTEGER NOT NULL,
  pin_number TEXT NOT NULL,
  function_name TEXT NOT NULL,
  direction TEXT NOT NULL DEFAULT 'unknown',
  active_low INTEGER NOT NULL DEFAULT 0,
  unit_name TEXT NOT NULL DEFAULT '',
  pin_role TEXT NOT NULL DEFAULT '',
  source_detail TEXT NOT NULL DEFAULT '',
  evidence_status TEXT NOT NULL DEFAULT 'machine_candidate',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (pin_number <> ''),
  CHECK (TRIM(pin_number) = pin_number),
  CHECK (function_name <> ''),
  CHECK (TRIM(function_name) = function_name),
  CHECK (
    direction IN ('input', 'output', 'bidirectional', 'passive', 'power', 'ground', 'nc', 'unknown')
  ),
  CHECK (active_low IN (0, 1)),
  CHECK (evidence_status IN ('machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (component_type_pinout_id, pin_number),
  FOREIGN KEY (component_type_pinout_id)
    REFERENCES component_type_pinouts (component_type_pinout_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE component_type_supplier_parts (
  component_type_supplier_part_id INTEGER PRIMARY KEY,
  component_type_id INTEGER NOT NULL,
  supplier_id INTEGER NOT NULL,
  supplier_part_number TEXT NOT NULL,
  manufacturer_part_number TEXT NOT NULL DEFAULT '',
  product_url TEXT NOT NULL DEFAULT '',
  lifecycle_status TEXT NOT NULL DEFAULT 'unknown',
  fit_status TEXT NOT NULL DEFAULT 'candidate',
  is_preferred INTEGER NOT NULL DEFAULT 0,
  evidence_status TEXT NOT NULL DEFAULT 'imported',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (supplier_part_number <> ''),
  CHECK (TRIM(supplier_part_number) = supplier_part_number),
  CHECK (manufacturer_part_number = '' OR TRIM(manufacturer_part_number) = manufacturer_part_number),
  CHECK (product_url = '' OR TRIM(product_url) = product_url),
  CHECK (lifecycle_status IN ('active', 'obsolete', 'not_recommended', 'unknown')),
  CHECK (fit_status IN ('candidate', 'verified_fit', 'wrong_part', 'unavailable', 'unknown')),
  CHECK (is_preferred IN (0, 1)),
  CHECK (evidence_status IN ('imported', 'machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (component_type_id, supplier_id, supplier_part_number),
  FOREIGN KEY (component_type_id) REFERENCES component_types (component_type_id) ON DELETE CASCADE,
  FOREIGN KEY (supplier_id) REFERENCES suppliers (supplier_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE component_types (
  component_type_id INTEGER PRIMARY KEY,
  category TEXT NOT NULL,
  type_name TEXT NOT NULL,
  package_id INTEGER,
  representative_value_text TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  evidence_status TEXT NOT NULL DEFAULT 'imported',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (category IN ('ic', 'oscillator')),
  CHECK (type_name <> ''),
  CHECK (TRIM(type_name) = type_name),
  CHECK (representative_value_text = '' OR TRIM(representative_value_text) = representative_value_text),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'unknown')),
  CHECK (evidence_status IN ('imported', 'machine_candidate', 'human_confirmed', 'rejected')),
  UNIQUE (category, type_name, package_id),
  FOREIGN KEY (package_id) REFERENCES packages (package_id)
) STRICT;

CREATE TABLE component_understanding_details (
  understanding_id INTEGER PRIMARY KEY,
  component_role TEXT NOT NULL DEFAULT '',
  generic_function TEXT NOT NULL DEFAULT '',
  board_specific_function TEXT NOT NULL DEFAULT '',
  inputs_summary TEXT NOT NULL DEFAULT '',
  outputs_summary TEXT NOT NULL DEFAULT '',
  control_pins_summary TEXT NOT NULL DEFAULT '',
  important_nets TEXT NOT NULL DEFAULT '',
  expected_behavior TEXT NOT NULL DEFAULT '',
  diagnostic_relevance TEXT NOT NULL DEFAULT '',
  failure_modes TEXT NOT NULL DEFAULT '',
  simulation_model_hint TEXT NOT NULL DEFAULT '',
  open_questions TEXT NOT NULL DEFAULT '',

  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE "components" (
  component_id INTEGER PRIMARY KEY,
  refdes TEXT NOT NULL UNIQUE,
  category TEXT NOT NULL,
  family_or_type TEXT NOT NULL DEFAULT '',
  value_text TEXT NOT NULL DEFAULT '',
  package_id INTEGER,
  datasheet_id INTEGER,
  footprint_id INTEGER,
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '', component_type_id INTEGER REFERENCES component_types (component_type_id),

  CHECK (refdes <> ''),
  CHECK (TRIM(refdes) = refdes),
  CHECK (category IN (
    'ic',
    'resistor',
    'capacitor',
    'diode',
    'transistor',
    'connector',
    'oscillator',
    'trace_cut',
    'other',
    'unknown'
  )),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'unknown')),
  FOREIGN KEY (package_id) REFERENCES packages (package_id),
  FOREIGN KEY (datasheet_id) REFERENCES datasheets (datasheet_id),
  FOREIGN KEY (footprint_id) REFERENCES footprints (footprint_id)
) STRICT;

CREATE TABLE connector_mates (
  connector_mate_id INTEGER PRIMARY KEY,
  from_component_id INTEGER NOT NULL,
  to_component_id INTEGER NOT NULL,
  assembly_state TEXT NOT NULL DEFAULT 'normal_installed',
  orientation_status TEXT NOT NULL DEFAULT 'unknown',
  status TEXT NOT NULL DEFAULT 'proposed',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (from_component_id <> to_component_id),
  CHECK (assembly_state IN ('normal_installed', 'removed', 'service', 'unknown')),
  CHECK (orientation_status IN ('confirmed', 'uncertain', 'reversed_possible', 'unknown')),
  CHECK (status IN ('proposed', 'confirmed', 'rejected', 'uncertain')),
  UNIQUE (from_component_id, to_component_id, assembly_state),
  FOREIGN KEY (from_component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (to_component_id) REFERENCES components (component_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE connector_pin_mates (
  connector_pin_mate_id INTEGER PRIMARY KEY,
  connector_mate_id INTEGER NOT NULL,
  from_component_pin_id INTEGER NOT NULL,
  to_component_pin_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'proposed',
  evidence_summary TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (from_component_pin_id <> to_component_pin_id),
  CHECK (status IN ('proposed', 'confirmed', 'rejected', 'uncertain')),
  UNIQUE (connector_mate_id, from_component_pin_id),
  UNIQUE (connector_mate_id, to_component_pin_id),
  FOREIGN KEY (connector_mate_id) REFERENCES connector_mates (connector_mate_id) ON DELETE CASCADE,
  FOREIGN KEY (from_component_pin_id) REFERENCES component_pins (
    component_pin_id
  ) ON DELETE CASCADE,
  FOREIGN KEY (to_component_pin_id) REFERENCES component_pins (component_pin_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE datasheets (
  datasheet_id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  manufacturer TEXT NOT NULL DEFAULT '',
  source_artifact_id INTEGER NOT NULL UNIQUE,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (title <> ''),
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE evidence_items (
  evidence_id INTEGER PRIMARY KEY,
  evidence_type TEXT NOT NULL,
  source_artifact_id INTEGER,
  summary TEXT NOT NULL,
  locator TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'unknown',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (summary <> ''),
  CHECK (
    evidence_type IN (
      'schematic_label',
      'schematic_trace',
      'datasheet',
      'measurement',
      'photo_inspection',
      'carryforward',
      'manual_note'
    )
  ),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE extraction_runs (
  extraction_run_id INTEGER PRIMARY KEY,
  run_type TEXT NOT NULL,
  tool_name TEXT NOT NULL DEFAULT '',
  tool_version TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  parameters_json TEXT NOT NULL DEFAULT '{}',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (
    run_type IN (
      'schematic_svg', 'datasheet', 'photo', 'carryforward_import', 'manual_import', 'other'
    )
  ),
  CHECK (status IN ('running', 'completed', 'failed', 'superseded'))
) STRICT;

CREATE TABLE footprints (
  footprint_id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  source_artifact_id INTEGER NOT NULL UNIQUE,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (name <> ''),
  CHECK (TRIM(name) = name),
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE human_action_log (
  event_id INTEGER PRIMARY KEY,
  occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  actor TEXT NOT NULL DEFAULT '',
  surface TEXT NOT NULL DEFAULT '',
  action_name TEXT NOT NULL,
  entity_type TEXT NOT NULL DEFAULT '',
  entity_id TEXT NOT NULL DEFAULT '',
  request_path TEXT NOT NULL DEFAULT '',
  before_json TEXT NOT NULL DEFAULT '',
  after_json TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT ''
) STRICT;

CREATE TABLE named_signals (
  signal_name TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'active',
  source TEXT NOT NULL DEFAULT 'project_curated',
  decided_at TEXT NOT NULL DEFAULT '2026-06-21',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (signal_name <> ''),
  CHECK (TRIM(signal_name) = signal_name),
  CHECK (INSTR(signal_name, '?') = 0),
  CHECK (status IN ('active', 'deprecated', 'rejected')),
  CHECK (source <> '')
) STRICT;

CREATE TABLE net_names (
  net_name_id INTEGER PRIMARY KEY,
  net_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  name_type TEXT NOT NULL,
  source_artifact_id INTEGER,
  confidence TEXT NOT NULL DEFAULT 'unknown',
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',

  UNIQUE (net_id, name, name_type),
  CHECK (name <> ''),
  CHECK (TRIM(name) = name),
  CHECK (
    name_type IN (
      'schematic_label',
      'human_alias',
      'legacy_label',
      'export_name',
      'raw_uncertain_label'
    )
  ),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (status IN ('active', 'rejected', 'deprecated', 'uncertain')),
  FOREIGN KEY (net_id) REFERENCES nets (net_id) ON DELETE CASCADE,
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE net_understanding_details (
  understanding_id INTEGER PRIMARY KEY,
  signal_role TEXT NOT NULL DEFAULT '',
  polarity_meaning TEXT NOT NULL DEFAULT '',
  source_summary TEXT NOT NULL DEFAULT '',
  sink_summary TEXT NOT NULL DEFAULT '',
  expected_behavior TEXT NOT NULL DEFAULT '',
  related_nets TEXT NOT NULL DEFAULT '',
  bus_domain TEXT NOT NULL DEFAULT '',
  diagnostic_relevance TEXT NOT NULL DEFAULT '',
  measurement_expectation TEXT NOT NULL DEFAULT '',
  simulation_signal_hint TEXT NOT NULL DEFAULT '',
  open_questions TEXT NOT NULL DEFAULT '',

  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE "nets" (
  net_id INTEGER PRIMARY KEY,
  name_source TEXT NOT NULL DEFAULT 'generated',
  explicit_name TEXT,
  base_signal TEXT NOT NULL DEFAULT '',
  polarity TEXT NOT NULL DEFAULT 'normal',
  domain TEXT NOT NULL DEFAULT '',
  net_class TEXT NOT NULL DEFAULT 'signal',
  status TEXT NOT NULL DEFAULT 'active',
  description TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (
    name_source IN (
      'schematic_label', 'human_assigned', 'generated', 'datasheet', 'legacy_reference', 'unknown'
    )
  ),
  CHECK (
    (
      name_source IN ('schematic_label', 'human_assigned', 'datasheet', 'legacy_reference')
      AND explicit_name IS NOT NULL
      AND explicit_name <> ''
      AND TRIM(explicit_name) = explicit_name
      AND INSTR(explicit_name, '?') = 0
    )
    OR
    (
      name_source IN ('generated', 'unknown')
      AND explicit_name IS NULL
    )
  ),
  CHECK (polarity IN ('normal', 'active_low', 'differential_p', 'differential_n', 'unknown')),
  CHECK (net_class IN ('signal', 'power', 'ground', 'clock', 'reset', 'bus', 'control', 'unknown')),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'uncertain'))
) STRICT;

CREATE TABLE packages (
  package_id INTEGER PRIMARY KEY,
  package_name TEXT NOT NULL UNIQUE,
  pin_count INTEGER,
  mounting TEXT NOT NULL DEFAULT 'unknown',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (package_name <> ''),
  CHECK (TRIM(package_name) = package_name),
  CHECK (pin_count IS NULL OR pin_count > 0),
  CHECK (mounting IN ('through_hole', 'smd', 'socketed', 'mixed', 'unknown'))
) STRICT;

CREATE TABLE "pin_truth" (
  component_pin_id INTEGER PRIMARY KEY,
  connectivity_state TEXT NOT NULL,
  net_id INTEGER,
  decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  decided_by TEXT NOT NULL DEFAULT '',
  evidence_summary TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (connectivity_state IN ('connected', 'no_connect', 'unknown', 'mechanical_only')),
  CHECK (
    (connectivity_state = 'connected' AND net_id IS NOT NULL)
    OR
    (connectivity_state <> 'connected' AND net_id IS NULL)
  ),
  FOREIGN KEY (component_pin_id) REFERENCES component_pins (component_pin_id) ON DELETE CASCADE,
  FOREIGN KEY (net_id) REFERENCES nets (net_id)
) STRICT;

CREATE TABLE pin_understanding_details (
  understanding_id INTEGER PRIMARY KEY,
  pin_role TEXT NOT NULL DEFAULT '',
  gate_or_unit TEXT NOT NULL DEFAULT '',
  function_summary TEXT NOT NULL DEFAULT '',
  expected_behavior TEXT NOT NULL DEFAULT '',
  diagnostic_relevance TEXT NOT NULL DEFAULT '',
  measurement_expectation TEXT NOT NULL DEFAULT '',
  simulation_signal_hint TEXT NOT NULL DEFAULT '',
  open_questions TEXT NOT NULL DEFAULT '',

  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE schema_migrations (
  version TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  description TEXT NOT NULL DEFAULT ''
) STRICT;

CREATE TABLE schematic_one_pin_net_allowlist (
  allow_id TEXT PRIMARY KEY,
  required_label TEXT NOT NULL DEFAULT '',
  required_pin TEXT NOT NULL DEFAULT '',
  required_review_flag TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  reason TEXT NOT NULL,
  decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  decided_by TEXT NOT NULL DEFAULT '',
  evidence_summary TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (status IN ('active', 'retired')),
  CHECK (required_label <> '' OR required_pin <> '' OR required_review_flag <> ''),
  CHECK (reason <> '')
) STRICT;

CREATE TABLE schematic_pages (
  schematic_page_id INTEGER PRIMARY KEY,
  source_artifact_id INTEGER NOT NULL,
  page_number INTEGER NOT NULL DEFAULT 1,
  local_svg_path TEXT NOT NULL DEFAULT '',
  local_pdf_path TEXT NOT NULL DEFAULT '',
  width REAL,
  height REAL,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (page_number > 0),
  CHECK (width IS NULL OR width > 0),
  CHECK (height IS NULL OR height > 0),
  UNIQUE (source_artifact_id, page_number),
  FOREIGN KEY (source_artifact_id) REFERENCES source_artifacts (source_artifact_id)
) STRICT;

CREATE TABLE schematic_unconnected_pin_allowlist (
  allow_id TEXT PRIMARY KEY,
  required_pin TEXT NOT NULL,
  required_source TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  reason TEXT NOT NULL,
  decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  decided_by TEXT NOT NULL DEFAULT '',
  evidence_summary TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (required_pin <> ''),
  CHECK (status IN ('active', 'retired')),
  CHECK (reason <> '')
) STRICT;

CREATE TABLE source_artifacts (
  source_artifact_id INTEGER PRIMARY KEY,
  local_path TEXT UNIQUE,
  artifact_type TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  upstream_owner TEXT NOT NULL DEFAULT '',
  source_url TEXT NOT NULL DEFAULT '',
  sha256 TEXT NOT NULL DEFAULT '',
  provenance_status TEXT NOT NULL DEFAULT 'unknown',
  recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (local_path IS NOT NULL OR source_url LIKE 'https://%'),
  CHECK (local_path <> ''),
  CHECK (TRIM(local_path) = local_path),
  CHECK (artifact_type IN (
    'schematic_pdf',
    'schematic_svg',
    'datasheet',
    'footprint',
    'photo',
    'manual',
    'carryforward_csv',
    'carryforward_markdown',
    'measurement_protocol',
    'rom',
    'gal',
    'other'
  )),
  CHECK (provenance_status IN (
    'confirmed-url',
    'recorded-url',
    'directory-url-only',
    'needs-exact-url',
    'local-created',
    'unknown'
  ))
) STRICT;

CREATE TABLE subsystem_understanding_details (
  understanding_id INTEGER PRIMARY KEY,
  purpose TEXT NOT NULL DEFAULT '',
  boundaries TEXT NOT NULL DEFAULT '',
  key_components TEXT NOT NULL DEFAULT '',
  key_nets TEXT NOT NULL DEFAULT '',
  data_flow TEXT NOT NULL DEFAULT '',
  control_flow TEXT NOT NULL DEFAULT '',
  diagnostic_relevance TEXT NOT NULL DEFAULT '',
  open_questions TEXT NOT NULL DEFAULT '',

  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE suppliers (
  supplier_id INTEGER PRIMARY KEY,
  supplier_name TEXT NOT NULL UNIQUE,
  website_url TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (supplier_name <> ''),
  CHECK (TRIM(supplier_name) = supplier_name),
  CHECK (website_url = '' OR TRIM(website_url) = website_url)
) STRICT;

CREATE TABLE understanding_evidence (
  evidence_id INTEGER PRIMARY KEY,
  understanding_id INTEGER NOT NULL,
  evidence_kind TEXT NOT NULL,
  source_ref TEXT NOT NULL DEFAULT '',
  entity_kind TEXT NOT NULL DEFAULT '',
  entity_id TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  support_level TEXT NOT NULL DEFAULT 'context',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (
    evidence_kind IN (
      'schematic',
      'datasheet',
      'measurement',
      'ssot',
      'api_payload',
      'human_statement',
      'inference',
      'migration',
      'other'
    )
  ),
  CHECK (
    entity_kind IN (
      '',
      'board',
      'subsystem',
      'component',
      'net',
      'pin',
      'source_artifact',
      'diagnostic_note',
      'file',
      'api_payload',
      'migration',
      'human_statement',
      'other'
    )
  ),
  CHECK (support_level IN ('supports', 'contradicts', 'context', 'uncertain')),
  FOREIGN KEY (understanding_id) REFERENCES understanding_items (understanding_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE understanding_items (
  understanding_id INTEGER PRIMARY KEY,
  target_kind TEXT NOT NULL,
  board_id INTEGER,
  subsystem_id INTEGER,
  component_id INTEGER,
  net_id INTEGER,
  component_pin_id INTEGER,
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  details TEXT NOT NULL DEFAULT '',
  functional_block TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ai_draft',
  confidence TEXT NOT NULL DEFAULT 'low',
  source_kind TEXT NOT NULL DEFAULT 'ai_inferred',
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reviewed_by TEXT NOT NULL DEFAULT '',
  reviewed_at TEXT,
  supersedes_understanding_id INTEGER,
  notes TEXT NOT NULL DEFAULT '',

  CHECK (target_kind IN ('board', 'subsystem', 'component', 'net', 'pin')),
  CHECK (title <> ''),
  CHECK (TRIM(title) = title),
  CHECK (functional_block = '' OR TRIM(functional_block) = functional_block),
  CHECK (status IN ('ai_draft', 'human_confirmed', 'rejected', 'superseded')),
  CHECK (confidence IN ('low', 'medium', 'high', 'confirmed', 'unknown')),
  CHECK (
    source_kind IN (
      'ai_inferred',
      'human_entered',
      'datasheet_derived',
      'measurement_derived',
      'schematic_derived',
      'imported',
      'unknown'
    )
  ),
  CHECK (
    (
      target_kind = 'board'
      AND board_id IS NOT NULL
      AND subsystem_id IS NULL
      AND component_id IS NULL
      AND net_id IS NULL
      AND component_pin_id IS NULL
    )
    OR
    (
      target_kind = 'subsystem'
      AND board_id IS NULL
      AND subsystem_id IS NOT NULL
      AND component_id IS NULL
      AND net_id IS NULL
      AND component_pin_id IS NULL
    )
    OR
    (
      target_kind = 'component'
      AND board_id IS NULL
      AND subsystem_id IS NULL
      AND component_id IS NOT NULL
      AND net_id IS NULL
      AND component_pin_id IS NULL
    )
    OR
    (
      target_kind = 'net'
      AND board_id IS NULL
      AND subsystem_id IS NULL
      AND component_id IS NULL
      AND net_id IS NOT NULL
      AND component_pin_id IS NULL
    )
    OR
    (
      target_kind = 'pin'
      AND board_id IS NULL
      AND subsystem_id IS NULL
      AND component_id IS NULL
      AND net_id IS NULL
      AND component_pin_id IS NOT NULL
    )
  ),
  FOREIGN KEY (board_id) REFERENCES board_instances (board_id) ON DELETE CASCADE,
  FOREIGN KEY (subsystem_id) REFERENCES understanding_subsystems (subsystem_id) ON DELETE CASCADE,
  FOREIGN KEY (component_id) REFERENCES components (component_id) ON DELETE CASCADE,
  FOREIGN KEY (net_id) REFERENCES nets (net_id) ON DELETE CASCADE,
  FOREIGN KEY (component_pin_id) REFERENCES component_pins (component_pin_id) ON DELETE CASCADE,
  FOREIGN KEY (supersedes_understanding_id)
    REFERENCES understanding_items (understanding_id) ON DELETE SET NULL
) STRICT;

CREATE TABLE understanding_subsystems (
  subsystem_id INTEGER PRIMARY KEY,
  subsystem_key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',

  CHECK (subsystem_key <> ''),
  CHECK (TRIM(subsystem_key) = subsystem_key),
  CHECK (name <> ''),
  CHECK (status IN ('active', 'proposed', 'deprecated', 'unknown'))
) STRICT;

CREATE INDEX idx_bus_members_net ON bus_members (net_id);

CREATE INDEX idx_component_photo_assignments_photo
ON component_photo_assignments (photo_id);

CREATE INDEX idx_component_photo_pin1_positions_photo
ON component_photo_pin1_positions (photo_id);

CREATE INDEX idx_component_photo_pin_calibrations_component
ON component_photo_pin_calibrations (component_id);

CREATE INDEX idx_component_photo_pin_calibrations_photo
ON component_photo_pin_calibrations (photo_id);

CREATE INDEX idx_component_photo_pin_positions_component_pin
ON component_photo_pin_positions (component_pin_id);

CREATE INDEX idx_component_photo_pin_positions_photo
ON component_photo_pin_positions (photo_id);

CREATE INDEX idx_component_photo_positions_photo ON component_photo_positions (photo_id);

CREATE INDEX idx_component_pin1_orientation_photo
ON component_pin1_orientation (reference_photo_id);

CREATE INDEX idx_component_pins_component ON component_pins (component_id);

CREATE INDEX idx_component_schematic_positions_page ON component_schematic_positions (
  schematic_page_id
);

CREATE INDEX idx_component_socketing_source_artifact
ON component_socketing (source_artifact_id);

CREATE INDEX idx_component_supplier_parts_component
ON component_supplier_parts (component_id);

CREATE INDEX idx_component_supplier_parts_supplier
ON component_supplier_parts (supplier_id);

CREATE INDEX idx_component_type_datasheets_datasheet
ON component_type_datasheets (datasheet_id);

CREATE INDEX idx_component_type_datasheets_type
ON component_type_datasheets (component_type_id);

CREATE INDEX idx_component_type_pin_label_aliases_pin
ON component_type_pin_label_aliases (component_type_pin_id);

CREATE INDEX idx_component_type_pinouts_package
ON component_type_pinouts (package_id);

CREATE INDEX idx_component_type_pinouts_type
ON component_type_pinouts (component_type_id);

CREATE INDEX idx_component_type_pins_pinout
ON component_type_pins (component_type_pinout_id);

CREATE INDEX idx_component_type_supplier_parts_supplier
ON component_type_supplier_parts (supplier_id);

CREATE INDEX idx_component_type_supplier_parts_type
ON component_type_supplier_parts (component_type_id);

CREATE INDEX idx_component_types_category ON component_types (category);

CREATE INDEX idx_component_types_package ON component_types (package_id);

CREATE INDEX idx_components_category ON components (category);

CREATE INDEX idx_components_component_type
ON components (component_type_id);

CREATE INDEX idx_components_datasheet ON components (datasheet_id);

CREATE INDEX idx_components_footprint ON components (footprint_id);

CREATE INDEX idx_components_package ON components (package_id);

CREATE INDEX idx_connector_mates_to_component ON connector_mates (to_component_id);

CREATE INDEX idx_connector_pin_mates_from_pin ON connector_pin_mates (from_component_pin_id);

CREATE INDEX idx_connector_pin_mates_to_pin ON connector_pin_mates (to_component_pin_id);

CREATE INDEX idx_evidence_items_source_artifact ON evidence_items (source_artifact_id);

CREATE INDEX idx_human_action_log_action ON human_action_log (action_name, occurred_at);

CREATE INDEX idx_net_names_source_artifact ON net_names (source_artifact_id);

CREATE INDEX idx_nets_class ON nets (net_class);

CREATE INDEX idx_nets_domain ON nets (domain);

CREATE INDEX idx_pin_truth_net ON pin_truth (net_id);

CREATE INDEX idx_schematic_one_pin_allowlist_label
ON schematic_one_pin_net_allowlist (required_label)
WHERE status = 'active' AND required_label <> '';

CREATE INDEX idx_schematic_one_pin_allowlist_pin
ON schematic_one_pin_net_allowlist (required_pin)
WHERE status = 'active' AND required_pin <> '';

CREATE INDEX idx_schematic_unconnected_pin_allowlist_pin
ON schematic_unconnected_pin_allowlist (required_pin)
WHERE status = 'active';

CREATE INDEX idx_understanding_evidence_entity
ON understanding_evidence (entity_kind, entity_id);

CREATE INDEX idx_understanding_evidence_item
ON understanding_evidence (understanding_id);

CREATE INDEX idx_understanding_items_functional_block
ON understanding_items (functional_block);

CREATE INDEX idx_understanding_items_status
ON understanding_items (status, confidence);

CREATE INDEX idx_understanding_items_target
ON understanding_items (target_kind, board_id, subsystem_id, component_id, net_id, component_pin_id);

CREATE UNIQUE INDEX one_bit_index_per_bus
ON bus_members (bus_id, bit_index)
WHERE bit_index IS NOT NULL;

CREATE UNIQUE INDEX one_explicit_net_name ON nets (explicit_name)
    WHERE explicit_name IS NOT NULL;

CREATE UNIQUE INDEX one_preferred_supplier_part_per_component_supplier
ON component_supplier_parts (component_id, supplier_id)
WHERE is_preferred = 1;

CREATE UNIQUE INDEX one_preferred_supplier_part_per_component_type_supplier
ON component_type_supplier_parts (component_type_id, supplier_id)
WHERE is_preferred = 1;

CREATE UNIQUE INDEX one_primary_datasheet_per_component_type
ON component_type_datasheets (component_type_id)
WHERE relationship = 'primary';

CREATE VIEW v_board_photos AS
SELECT
  bp.photo_id,
  bp.board,
  bp.side,
  bp.view_name,
  bp.source_artifact_id,
  sa.local_path,
  bp.width_px,
  bp.height_px,
  sa.source_url,
  sa.provenance_status,
  bp.notes
FROM board_photos AS bp
INNER JOIN source_artifacts AS sa ON bp.source_artifact_id = sa.source_artifact_id;

CREATE VIEW v_board_understanding_current AS
SELECT
  current.*,
  detail.purpose,
  detail.architecture_summary,
  detail.bus_domain_summary,
  detail.clocking_summary,
  detail.memory_cache_summary,
  detail.host_interface_summary,
  detail.reset_config_summary,
  detail.known_good_baseline,
  detail.current_diagnostic_summary,
  detail.simulation_scope,
  detail.open_questions
FROM v_understanding_items_current AS current
LEFT JOIN board_understanding_details AS detail
  ON current.understanding_id = detail.understanding_id
WHERE current.target_kind = 'board';

CREATE VIEW v_component_photo_pin1_positions AS
SELECT
  c.refdes,
  c.category,
  cppp.photo_id,
  bp.view_name,
  cppp.x,
  cppp.y,
  cppp.anchor,
  cppp.body_width_px,
  cppp.body_height_px,
  cppp.confidence,
  cppp.source_kind,
  cppp.derivation_method,
  cppp.notes
FROM component_photo_pin1_positions AS cppp
INNER JOIN components AS c ON cppp.component_id = c.component_id
INNER JOIN board_photos AS bp ON cppp.photo_id = bp.photo_id;

CREATE VIEW v_component_photo_pin_calibrations AS
SELECT
  cppc.component_photo_pin_calibration_id,
  cppc.component_id,
  wc.refdes,
  wc.category,
  wc.family_or_type,
  wc.package_name,
  wc.pin_count,
  cppc.photo_id,
  bp.view_name,
  bp.local_path,
  bp.width_px,
  bp.height_px,
  cppc.footprint_view,
  cppc.package_family,
  cppc.package_footprint,
  cppc.projection_method,
  cppc.reference_pin_number,
  cppc.pin1_x,
  cppc.pin1_y,
  cppc.pin1_x * bp.width_px AS pin1_x_px,
  cppc.pin1_y * bp.height_px AS pin1_y_px,
  cppc.reference_x,
  cppc.reference_y,
  cppc.reference_x * bp.width_px AS reference_x_px,
  cppc.reference_y * bp.height_px AS reference_y_px,
  cppc.bbox_x1,
  cppc.bbox_y1,
  cppc.bbox_x2,
  cppc.bbox_y2,
  cppc.bbox_x1 * bp.width_px AS bbox_x1_px,
  cppc.bbox_y1 * bp.height_px AS bbox_y1_px,
  cppc.bbox_x2 * bp.width_px AS bbox_x2_px,
  cppc.bbox_y2 * bp.height_px AS bbox_y2_px,
  cppc.pin_ring_x1,
  cppc.pin_ring_y1,
  cppc.pin_ring_x2,
  cppc.pin_ring_y2,
  cppc.pin_ring_x1 * bp.width_px AS pin_ring_x1_px,
  cppc.pin_ring_y1 * bp.height_px AS pin_ring_y1_px,
  cppc.pin_ring_x2 * bp.width_px AS pin_ring_x2_px,
  cppc.pin_ring_y2 * bp.height_px AS pin_ring_y2_px,
  cppc.side_pin_counts_json,
  cppc.pad_geometry_json,
  cppc.confidence,
  cppc.source_kind,
  cppc.notes,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number
FROM component_photo_pin_calibrations AS cppc
INNER JOIN v_web_components AS wc ON cppc.component_id = wc.component_id
INNER JOIN v_component_refdes_sort AS crs ON wc.component_id = crs.component_id
INNER JOIN v_board_photos AS bp ON cppc.photo_id = bp.photo_id
ORDER BY
  bp.photo_id,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number,
  wc.refdes,
  cppc.footprint_view;

CREATE VIEW v_component_photo_pin_positions AS
SELECT
  cpp.component_photo_pin_position_id,
  cpp.photo_id,
  bp.view_name,
  bp.local_path,
  bp.width_px,
  bp.height_px,
  wc.component_id,
  wc.refdes,
  wc.category,
  wc.family_or_type,
  wc.value_text,
  wc.package_name,
  wc.pin_count,
  cp.component_pin_id,
  cp.pin_number,
  cp.pin_label,
  pt.net_id,
  dn.canonical_name AS net_display_name,
  cpp.x,
  cpp.y,
  cpp.x * bp.width_px AS x_px,
  cpp.y * bp.height_px AS y_px,
  cpp.source_kind,
  cpp.confidence,
  cpp.derivation_method,
  cpp.reference_pin_number,
  cpp.reference_x,
  cpp.reference_y,
  cpp.footprint_view,
  cpp.notes,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number,
  cps.pin_sort_text,
  cps.pin_sort_is_number,
  cps.pin_sort_number
FROM component_photo_pin_positions AS cpp
INNER JOIN component_pins AS cp ON cpp.component_pin_id = cp.component_pin_id
INNER JOIN v_web_components AS wc ON cp.component_id = wc.component_id
INNER JOIN v_board_photos AS bp ON cpp.photo_id = bp.photo_id
INNER JOIN v_component_refdes_sort AS crs ON wc.component_id = crs.component_id
INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
LEFT JOIN pin_truth AS pt ON cp.component_pin_id = pt.component_pin_id
LEFT JOIN v_net_display_names AS dn ON pt.net_id = dn.net_id
ORDER BY
  bp.photo_id,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number,
  wc.refdes,
  cps.pin_sort_is_number DESC,
  cps.pin_sort_number,
  cps.pin_sort_text;

CREATE VIEW v_component_photo_visual_positions AS
WITH pin_boxes AS (
  SELECT
    cp.component_id,
    cpp.photo_id,
    MIN(cpp.x) AS pin_bbox_x1,
    MIN(cpp.y) AS pin_bbox_y1,
    MAX(cpp.x) AS pin_bbox_x2,
    MAX(cpp.y) AS pin_bbox_y2,
    COUNT(*) AS photo_pin_count,
    CASE
      WHEN SUM(CASE WHEN cpp.confidence = 'confirmed' THEN 1 ELSE 0 END) > 0 THEN 'confirmed'
      WHEN SUM(CASE WHEN cpp.confidence = 'high' THEN 1 ELSE 0 END) > 0 THEN 'high'
      WHEN SUM(CASE WHEN cpp.confidence = 'medium' THEN 1 ELSE 0 END) > 0 THEN 'medium'
      WHEN SUM(CASE WHEN cpp.confidence = 'low' THEN 1 ELSE 0 END) > 0 THEN 'low'
      ELSE 'unknown'
    END AS pin_box_confidence
  FROM component_photo_pin_positions AS cpp
  INNER JOIN component_pins AS cp ON cpp.component_pin_id = cp.component_pin_id
  GROUP BY cp.component_id, cpp.photo_id
),
calibration_boxes AS (
  SELECT
    component_id,
    photo_id,
    MIN(pin_ring_x1) AS pin_ring_x1,
    MIN(pin_ring_y1) AS pin_ring_y1,
    MAX(pin_ring_x2) AS pin_ring_x2,
    MAX(pin_ring_y2) AS pin_ring_y2,
    COUNT(*) AS calibration_count,
    CASE
      WHEN SUM(CASE WHEN confidence = 'confirmed' THEN 1 ELSE 0 END) > 0 THEN 'confirmed'
      WHEN SUM(CASE WHEN confidence = 'high' THEN 1 ELSE 0 END) > 0 THEN 'high'
      WHEN SUM(CASE WHEN confidence = 'medium' THEN 1 ELSE 0 END) > 0 THEN 'medium'
      WHEN SUM(CASE WHEN confidence = 'low' THEN 1 ELSE 0 END) > 0 THEN 'low'
      ELSE 'unknown'
    END AS calibration_confidence,
    CASE
      WHEN SUM(CASE WHEN source_kind = 'human' THEN 1 ELSE 0 END) > 0 THEN 'human'
      WHEN SUM(CASE WHEN source_kind = 'derived' THEN 1 ELSE 0 END) > 0 THEN 'derived'
      WHEN SUM(CASE WHEN source_kind = 'machine' THEN 1 ELSE 0 END) > 0 THEN 'machine'
      WHEN SUM(CASE WHEN source_kind = 'carryforward' THEN 1 ELSE 0 END) > 0 THEN 'carryforward'
      ELSE 'unknown'
    END AS calibration_source_kind
  FROM component_photo_pin_calibrations
  GROUP BY component_id, photo_id
),
visual_keys AS (
  SELECT component_id, photo_id FROM component_photo_positions
  UNION
  SELECT component_id, photo_id FROM pin_boxes
  UNION
  SELECT component_id, photo_id FROM calibration_boxes
),
canonical AS (
  SELECT
    vk.component_id,
    vk.photo_id,
    cpp.component_photo_position_id,
    cpp.x AS body_x,
    cpp.y AS body_y,
    cpp.bbox_x1 AS body_bbox_x1,
    cpp.bbox_y1 AS body_bbox_y1,
    cpp.bbox_x2 AS body_bbox_x2,
    cpp.bbox_y2 AS body_bbox_y2,
    cpp.confidence AS body_confidence,
    cpp.source_kind AS body_source_kind,
    pb.pin_bbox_x1,
    pb.pin_bbox_y1,
    pb.pin_bbox_x2,
    pb.pin_bbox_y2,
    pb.photo_pin_count,
    pb.pin_box_confidence,
    cb.pin_ring_x1,
    cb.pin_ring_y1,
    cb.pin_ring_x2,
    cb.pin_ring_y2,
    cb.calibration_count,
    cb.calibration_confidence,
    cb.calibration_source_kind,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN 'component_photo_positions'
      WHEN cb.calibration_count IS NOT NULL THEN 'pin_calibration'
      WHEN pb.photo_pin_count >= 2 THEN 'photo_pin_positions'
      ELSE 'component_photo_positions'
    END AS visual_geometry_source,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.bbox_x1
      WHEN cb.calibration_count IS NOT NULL THEN cb.pin_ring_x1
      WHEN pb.photo_pin_count >= 2 THEN pb.pin_bbox_x1
      ELSE cpp.bbox_x1
    END AS bbox_x1,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.bbox_y1
      WHEN cb.calibration_count IS NOT NULL THEN cb.pin_ring_y1
      WHEN pb.photo_pin_count >= 2 THEN pb.pin_bbox_y1
      ELSE cpp.bbox_y1
    END AS bbox_y1,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.bbox_x2
      WHEN cb.calibration_count IS NOT NULL THEN cb.pin_ring_x2
      WHEN pb.photo_pin_count >= 2 THEN pb.pin_bbox_x2
      ELSE cpp.bbox_x2
    END AS bbox_x2,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.bbox_y2
      WHEN cb.calibration_count IS NOT NULL THEN cb.pin_ring_y2
      WHEN pb.photo_pin_count >= 2 THEN pb.pin_bbox_y2
      ELSE cpp.bbox_y2
    END AS bbox_y2,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.confidence
      WHEN cb.calibration_count IS NOT NULL THEN cb.calibration_confidence
      WHEN pb.photo_pin_count >= 2 THEN pb.pin_box_confidence
      ELSE COALESCE(cpp.confidence, 'unknown')
    END AS confidence,
    CASE
      WHEN cpp.component_photo_position_id IS NOT NULL
      AND cpp.bbox_x1 IS NOT NULL
      AND cpp.bbox_y1 IS NOT NULL
      AND cpp.bbox_x2 IS NOT NULL
      AND cpp.bbox_y2 IS NOT NULL THEN cpp.source_kind
      WHEN cb.calibration_count IS NOT NULL THEN cb.calibration_source_kind
      WHEN pb.photo_pin_count >= 2 THEN 'derived'
      ELSE COALESCE(cpp.source_kind, 'unknown')
    END AS source_kind
  FROM visual_keys AS vk
  LEFT JOIN component_photo_positions AS cpp
    ON cpp.component_id = vk.component_id
   AND cpp.photo_id = vk.photo_id
  LEFT JOIN pin_boxes AS pb
    ON pb.component_id = vk.component_id
   AND pb.photo_id = vk.photo_id
  LEFT JOIN calibration_boxes AS cb
    ON cb.component_id = vk.component_id
   AND cb.photo_id = vk.photo_id
)
SELECT
  canonical.component_photo_position_id,
  canonical.component_id,
  c.refdes,
  c.category,
  c.family_or_type,
  c.value_text,
  wc.package_name,
  wc.pin_count,
  canonical.photo_id,
  bp.view_name,
  bp.local_path,
  bp.width_px,
  bp.height_px,
  (canonical.bbox_x1 + canonical.bbox_x2) / 2.0 AS x,
  (canonical.bbox_y1 + canonical.bbox_y2) / 2.0 AS y,
  canonical.bbox_x1,
  canonical.bbox_y1,
  canonical.bbox_x2,
  canonical.bbox_y2,
  canonical.bbox_x1 * bp.width_px AS bbox_x1_px,
  canonical.bbox_y1 * bp.height_px AS bbox_y1_px,
  canonical.bbox_x2 * bp.width_px AS bbox_x2_px,
  canonical.bbox_y2 * bp.height_px AS bbox_y2_px,
  canonical.confidence,
  canonical.source_kind,
  canonical.visual_geometry_source,
  canonical.photo_pin_count,
  canonical.calibration_count,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number
FROM canonical
INNER JOIN components AS c ON canonical.component_id = c.component_id
INNER JOIN v_web_components AS wc ON canonical.component_id = wc.component_id
INNER JOIN v_component_refdes_sort AS crs ON canonical.component_id = crs.component_id
INNER JOIN v_board_photos AS bp ON canonical.photo_id = bp.photo_id
WHERE canonical.bbox_x1 IS NOT NULL
  AND canonical.bbox_y1 IS NOT NULL
  AND canonical.bbox_x2 IS NOT NULL
  AND canonical.bbox_y2 IS NOT NULL
ORDER BY
  bp.photo_id,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number,
  c.refdes;

CREATE VIEW v_component_pin1_orientation AS
SELECT
  cpo.component_id,
  c.refdes,
  cpo.reference_photo_id,
  bp.board AS reference_photo_board,
  bp.side AS reference_photo_side,
  bp.view_name AS reference_photo_view_name,
  cpo.horizontal_position,
  cpo.vertical_position,
  cpo.numbering_direction,
  cpo.confidence,
  cpo.source_kind,
  cpo.notes,
  CASE
    WHEN
      cpo.vertical_position = 'unknown'
      AND cpo.horizontal_position = 'unknown'
      THEN ''
    ELSE cpo.vertical_position || '-' || cpo.horizontal_position
  END AS pin1_anchor
FROM component_pin1_orientation AS cpo
INNER JOIN components AS c ON cpo.component_id = c.component_id
LEFT JOIN board_photos AS bp ON cpo.reference_photo_id = bp.photo_id;

CREATE VIEW v_component_pin_sort AS
SELECT
  cp.component_pin_id,
  cp.component_id,
  cp.pin_number,
  cp.pin_number AS pin_sort_text,
  CASE
    WHEN cp.pin_number NOT GLOB '*[^0-9]*' THEN 1
    ELSE 0
  END AS pin_sort_is_number,
  CASE
    WHEN cp.pin_number NOT GLOB '*[^0-9]*' THEN CAST(cp.pin_number AS INTEGER)
    ELSE 999999
  END AS pin_sort_number
FROM component_pins AS cp;

CREATE VIEW v_component_pin_type_audit AS
WITH labeled AS (
  SELECT
    c.component_id,
    c.refdes,
    cp.component_pin_id,
    cp.pin_number,
    cp.pin_label AS component_pin_label,
    cp.package_pin_name,
    ct.component_type_id,
    ct.type_name,
    ctp.component_type_pinout_id,
    ctp.evidence_status AS pinout_evidence_status,
    ctpin.component_type_pin_id,
    ctpin.function_name AS type_function_name,
    ctpin.direction AS type_direction,
    ctpin.active_low AS type_active_low,
    ctpin.evidence_status AS type_pin_evidence_status,
    ctpin.source_detail AS type_pin_source_detail
  FROM component_pins AS cp
  INNER JOIN components AS c
    ON c.component_id = cp.component_id
  LEFT JOIN component_types AS ct
    ON ct.component_type_id = c.component_type_id
  LEFT JOIN component_type_pinouts AS ctp
    ON ctp.component_type_id = ct.component_type_id
    AND ctp.package_id = COALESCE(c.package_id, ct.package_id)
  LEFT JOIN component_type_pins AS ctpin
    ON ctpin.component_type_pinout_id = ctp.component_type_pinout_id
    AND ctpin.pin_number = cp.pin_number
  WHERE c.category IN ('ic', 'oscillator')
),
normalized AS (
  SELECT
    labeled.*,
    UPPER(
      REPLACE(
        REPLACE(
          REPLACE(
            REPLACE(
              REPLACE(
                REPLACE(TRIM(component_pin_label), '/', ''),
                '~',
                ''
              ),
              '{',
              ''
            ),
            '}',
            ''
          ),
          ' ',
          ''
        ),
        '\\',
        ''
      )
    ) AS component_pin_label_norm,
    UPPER(
      REPLACE(
        REPLACE(
          REPLACE(
            REPLACE(
              REPLACE(
                REPLACE(TRIM(COALESCE(type_function_name, '')), '/', ''),
                '~',
                ''
              ),
              '{',
              ''
            ),
            '}',
            ''
          ),
          ' ',
          ''
        ),
        '\\',
        ''
      )
    ) AS type_function_name_norm
  FROM labeled
),
alias_checked AS (
  SELECT
    normalized.*,
    CASE
      WHEN EXISTS (
        SELECT 1
        FROM component_type_pin_label_aliases AS alias
        WHERE
          alias.component_type_pin_id = normalized.component_type_pin_id
          AND alias.evidence_status <> 'rejected'
          AND UPPER(
            REPLACE(
              REPLACE(
                REPLACE(
                  REPLACE(
                    REPLACE(
                      REPLACE(TRIM(alias.alias_label), '/', ''),
                      '~',
                      ''
                    ),
                    '{',
                    ''
                  ),
                  '}',
                  ''
                ),
                ' ',
                ''
              ),
              '\\',
              ''
            )
          ) = normalized.component_pin_label_norm
      ) THEN 1
      ELSE 0
    END AS has_type_label_alias
  FROM normalized
)
SELECT
  alias_checked.*,
  CASE
    WHEN component_type_id IS NULL THEN 'no_component_type'
    WHEN component_type_pinout_id IS NULL THEN 'no_type_pinout'
    WHEN component_type_pin_id IS NULL THEN 'no_type_pin'
    WHEN TRIM(component_pin_label) = '' THEN 'no_component_pin_label'
    WHEN component_pin_label_norm = type_function_name_norm THEN 'label_match'
    WHEN has_type_label_alias = 1 THEN 'label_alias_match'
    ELSE 'label_mismatch'
  END AS audit_status
FROM alias_checked;

CREATE VIEW v_component_refdes_sort AS
SELECT
  c.component_id,
  c.refdes,
  RTRIM(c.refdes, '0123456789') AS refdes_sort_prefix,
  CASE
    WHEN c.refdes GLOB '*[0-9]'
      THEN CAST(SUBSTR(c.refdes, LENGTH(RTRIM(c.refdes, '0123456789')) + 1) AS INTEGER)
    ELSE -1
  END AS refdes_sort_number,
  CASE
    WHEN c.refdes GLOB '*[0-9]' THEN 1
    ELSE 0
  END AS refdes_sort_has_number
FROM components AS c;

CREATE VIEW v_component_supplier_parts AS
SELECT
  csp.component_supplier_part_id,
  csp.component_id,
  c.refdes,
  csp.supplier_id,
  s.supplier_name,
  csp.supplier_part_number,
  csp.manufacturer_part_number,
  csp.product_url,
  csp.lifecycle_status,
  csp.fit_status,
  csp.is_preferred,
  csp.notes,
  'component' AS source_scope,
  NULL AS component_type_id,
  '' AS type_name,
  NULL AS component_type_supplier_part_id,
  '' AS evidence_status
FROM component_supplier_parts AS csp
INNER JOIN components AS c ON csp.component_id = c.component_id
INNER JOIN suppliers AS s ON csp.supplier_id = s.supplier_id
UNION ALL
SELECT
  -ctsp.component_type_supplier_part_id AS component_supplier_part_id,
  c.component_id,
  c.refdes,
  ctsp.supplier_id,
  s.supplier_name,
  ctsp.supplier_part_number,
  ctsp.manufacturer_part_number,
  ctsp.product_url,
  ctsp.lifecycle_status,
  ctsp.fit_status,
  ctsp.is_preferred,
  ctsp.notes,
  'component_type' AS source_scope,
  ct.component_type_id,
  ct.type_name,
  ctsp.component_type_supplier_part_id,
  ctsp.evidence_status
FROM components AS c
INNER JOIN component_types AS ct
  ON ct.component_type_id = c.component_type_id
INNER JOIN component_type_supplier_parts AS ctsp
  ON ctsp.component_type_id = ct.component_type_id
INNER JOIN suppliers AS s
  ON s.supplier_id = ctsp.supplier_id;

CREATE VIEW v_component_type_members AS
SELECT
  ct.component_type_id,
  ct.category,
  ct.type_name,
  c.component_id,
  c.refdes,
  c.value_text,
  COALESCE(p.package_name, '') AS package_name
FROM component_types AS ct
INNER JOIN components AS c
  ON c.component_type_id = ct.component_type_id
LEFT JOIN packages AS p
  ON p.package_id = ct.package_id;

CREATE VIEW v_component_type_pinout_summary AS
SELECT
  ctp.component_type_pinout_id,
  ct.component_type_id,
  ct.type_name,
  COALESCE(p.package_name, '') AS package_name,
  ctp.pin_count AS expected_pin_count,
  COUNT(ctpin.component_type_pin_id) AS extracted_pin_count,
  ctp.pinout_source,
  ctp.evidence_status,
  ctp.notes
FROM component_type_pinouts AS ctp
INNER JOIN component_types AS ct
  ON ct.component_type_id = ctp.component_type_id
LEFT JOIN packages AS p
  ON p.package_id = ctp.package_id
LEFT JOIN component_type_pins AS ctpin
  ON ctpin.component_type_pinout_id = ctp.component_type_pinout_id
GROUP BY
  ctp.component_type_pinout_id,
  ct.component_type_id,
  ct.type_name,
  p.package_name,
  ctp.pin_count,
  ctp.pinout_source,
  ctp.evidence_status,
  ctp.notes;

CREATE VIEW v_component_types AS
SELECT
  ct.component_type_id,
  ct.category,
  ct.type_name,
  ct.representative_value_text,
  COALESCE(p.package_name, '') AS package_name,
  p.pin_count AS package_pin_count,
  ct.status,
  ct.evidence_status,
  COALESCE(d.title, '') AS primary_datasheet_title,
  COALESCE(sa.local_path, '') AS primary_datasheet_local_path,
  COALESCE(sa.source_url, '') AS primary_datasheet_url,
  COALESCE(
    (
      SELECT ctsp.supplier_part_number
      FROM component_type_supplier_parts AS ctsp
      INNER JOIN suppliers AS s ON s.supplier_id = ctsp.supplier_id
      WHERE
        ctsp.component_type_id = ct.component_type_id
        AND s.supplier_name = 'Mouser'
        AND ctsp.is_preferred = 1
      ORDER BY ctsp.component_type_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS mouser_part_number,
  COALESCE(
    (
      SELECT ctsp.product_url
      FROM component_type_supplier_parts AS ctsp
      INNER JOIN suppliers AS s ON s.supplier_id = ctsp.supplier_id
      WHERE
        ctsp.component_type_id = ct.component_type_id
        AND s.supplier_name = 'Mouser'
        AND ctsp.is_preferred = 1
      ORDER BY ctsp.component_type_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS mouser_product_url,
  COALESCE(
    (
      SELECT ctsp.supplier_part_number
      FROM component_type_supplier_parts AS ctsp
      INNER JOIN suppliers AS s ON s.supplier_id = ctsp.supplier_id
      WHERE
        ctsp.component_type_id = ct.component_type_id
        AND s.supplier_name = 'eBay'
        AND ctsp.is_preferred = 1
      ORDER BY ctsp.component_type_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS ebay_part_number,
  COALESCE(
    (
      SELECT ctsp.product_url
      FROM component_type_supplier_parts AS ctsp
      INNER JOIN suppliers AS s ON s.supplier_id = ctsp.supplier_id
      WHERE
        ctsp.component_type_id = ct.component_type_id
        AND s.supplier_name = 'eBay'
        AND ctsp.is_preferred = 1
      ORDER BY ctsp.component_type_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS ebay_product_url,
  (
    SELECT COUNT(*)
    FROM components AS c
    WHERE c.component_type_id = ct.component_type_id
  ) AS component_count,
  COALESCE(
    (
      SELECT GROUP_CONCAT(refdes, ', ')
      FROM (
        SELECT c.refdes
        FROM components AS c
        INNER JOIN v_component_refdes_sort AS crs
          ON crs.component_id = c.component_id
        WHERE c.component_type_id = ct.component_type_id
        ORDER BY
          crs.refdes_sort_prefix,
          crs.refdes_sort_has_number,
          crs.refdes_sort_number,
          c.refdes
      )
    ),
    ''
  ) AS component_refs,
  COALESCE(ctp.component_type_pinout_id, 0) AS primary_pinout_id,
  COALESCE(ctp.evidence_status, '') AS primary_pinout_status
FROM component_types AS ct
LEFT JOIN packages AS p
  ON p.package_id = ct.package_id
LEFT JOIN component_type_datasheets AS ctd
  ON ctd.component_type_id = ct.component_type_id
  AND ctd.relationship = 'primary'
LEFT JOIN datasheets AS d
  ON d.datasheet_id = ctd.datasheet_id
LEFT JOIN source_artifacts AS sa
  ON sa.source_artifact_id = d.source_artifact_id
LEFT JOIN component_type_pinouts AS ctp
  ON ctp.component_type_id = ct.component_type_id
  AND ctp.package_id = ct.package_id
  AND (
    (ctp.datasheet_id IS NULL AND ctd.datasheet_id IS NULL)
    OR ctp.datasheet_id = ctd.datasheet_id
  );

CREATE VIEW v_component_understanding_current AS
SELECT
  current.*,
  detail.component_role,
  detail.generic_function,
  detail.board_specific_function,
  detail.inputs_summary,
  detail.outputs_summary,
  detail.control_pins_summary,
  detail.important_nets,
  detail.expected_behavior,
  detail.diagnostic_relevance,
  detail.failure_modes,
  detail.simulation_model_hint,
  detail.open_questions
FROM v_understanding_items_current AS current
LEFT JOIN component_understanding_details AS detail
  ON current.understanding_id = detail.understanding_id
WHERE current.target_kind = 'component';

CREATE VIEW v_connector_pin_catalog AS
SELECT
  c.component_id,
  c.refdes,
  cp.component_pin_id,
  cp.pin_number,
  (
    SELECT COUNT(*)
    FROM component_pins AS counted_cp
    WHERE counted_cp.component_id = c.component_id
  ) AS connector_pin_count
FROM components AS c
INNER JOIN component_pins AS cp
  ON cp.component_id = c.component_id
WHERE
  c.status = 'active'
  AND c.category = 'connector';

CREATE VIEW v_datasheets AS
SELECT
  d.datasheet_id,
  d.title,
  d.manufacturer,
  d.source_artifact_id,
  sa.local_path,
  sa.source_url,
  sa.provenance_status,
  d.notes
FROM datasheets AS d
INNER JOIN source_artifacts AS sa ON d.source_artifact_id = sa.source_artifact_id;

CREATE VIEW v_footprints AS
SELECT
  f.footprint_id,
  f.name,
  f.source_artifact_id,
  sa.local_path,
  sa.source_url,
  sa.provenance_status,
  f.notes
FROM footprints AS f
INNER JOIN source_artifacts AS sa ON f.source_artifact_id = sa.source_artifact_id;

CREATE VIEW v_named_signals AS
SELECT
  signal_name,
  status,
  source,
  decided_at,
  notes
FROM named_signals
WHERE status = 'active'
ORDER BY signal_name ASC;

CREATE VIEW v_net_display_names AS
    SELECT
      n.net_id,
      n.explicit_name,
      g.generated_name,
      COALESCE(n.explicit_name, g.generated_name) AS canonical_name,
      CASE
        WHEN n.explicit_name IS NULL THEN 'generated'
        ELSE n.name_source
      END AS canonical_name_source
    FROM nets AS n
    INNER JOIN v_net_generated_names AS g ON n.net_id = g.net_id;

CREATE VIEW v_net_generated_names AS
    SELECT
      n.net_id,
      COALESCE(
        'N$' || (
          SELECT GROUP_CONCAT(participant.token, '__')
          FROM (
            SELECT c.refdes || '_' || REPLACE(REPLACE(cp.pin_number, '/', '_'), ' ', '_') AS token
            FROM pin_truth AS pt
            INNER JOIN component_pins AS cp ON pt.component_pin_id = cp.component_pin_id
            INNER JOIN components AS c ON cp.component_id = c.component_id
            INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
            INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
            WHERE
              pt.net_id = n.net_id
              AND pt.connectivity_state = 'connected'
            ORDER BY
              crs.refdes_sort_prefix ASC,
              crs.refdes_sort_has_number ASC,
              crs.refdes_sort_number ASC,
              c.refdes ASC,
              cps.pin_sort_is_number DESC,
              cps.pin_sort_number ASC,
              cps.pin_sort_text ASC
          ) AS participant
        ),
        'N$NET_' || n.net_id
      ) AS generated_name
    FROM nets AS n;

CREATE VIEW v_net_understanding_current AS
SELECT
  current.*,
  detail.signal_role,
  detail.polarity_meaning,
  detail.source_summary,
  detail.sink_summary,
  detail.expected_behavior,
  detail.related_nets,
  detail.bus_domain,
  detail.diagnostic_relevance,
  detail.measurement_expectation,
  detail.simulation_signal_hint,
  detail.open_questions
FROM v_understanding_items_current AS current
LEFT JOIN net_understanding_details AS detail
  ON current.understanding_id = detail.understanding_id
WHERE current.target_kind = 'net';

CREATE VIEW v_pin_understanding_current AS
SELECT
  current.*,
  detail.pin_role,
  detail.gate_or_unit,
  detail.function_summary,
  detail.expected_behavior,
  detail.diagnostic_relevance,
  detail.measurement_expectation,
  detail.simulation_signal_hint,
  detail.open_questions
FROM v_understanding_items_current AS current
LEFT JOIN pin_understanding_details AS detail
  ON current.understanding_id = detail.understanding_id
WHERE current.target_kind = 'pin';

CREATE VIEW v_subsystem_understanding_current AS
SELECT
  current.*,
  detail.purpose,
  detail.boundaries,
  detail.key_components,
  detail.key_nets,
  detail.data_flow,
  detail.control_flow,
  detail.diagnostic_relevance,
  detail.open_questions
FROM v_understanding_items_current AS current
LEFT JOIN subsystem_understanding_details AS detail
  ON current.understanding_id = detail.understanding_id
WHERE current.target_kind = 'subsystem';

CREATE VIEW v_understanding_items_current AS
SELECT
  ui.understanding_id,
  ui.target_kind,
  ui.board_id,
  bi.board_key,
  ui.subsystem_id,
  us.subsystem_key,
  us.name AS subsystem_name,
  ui.component_id,
  c.refdes,
  ui.net_id,
  dn.canonical_name AS net_canonical_name,
  ui.component_pin_id,
  pc.refdes AS pin_refdes,
  cp.pin_number,
  CASE ui.target_kind
    WHEN 'board' THEN bi.title
    WHEN 'subsystem' THEN us.name
    WHEN 'component' THEN c.refdes
    WHEN 'net' THEN COALESCE(dn.canonical_name, 'NET-' || ui.net_id)
    WHEN 'pin' THEN pc.refdes || '.' || cp.pin_number
    ELSE ''
  END AS target_label,
  CASE ui.target_kind
    WHEN 'board' THEN 'board:' || bi.board_key
    WHEN 'subsystem' THEN 'subsystem:' || us.subsystem_key
    WHEN 'component' THEN 'component:' || c.refdes
    WHEN 'net' THEN 'net:' || COALESCE(dn.canonical_name, ui.net_id)
    WHEN 'pin' THEN 'pin:' || pc.refdes || '.' || cp.pin_number
    ELSE ''
  END AS target_ref,
  ui.title,
  ui.summary,
  ui.details,
  ui.functional_block,
  ui.status,
  ui.confidence,
  ui.source_kind,
  ui.created_by,
  ui.created_at,
  ui.reviewed_by,
  ui.reviewed_at,
  ui.supersedes_understanding_id,
  ui.notes
FROM understanding_items AS ui
LEFT JOIN board_instances AS bi
  ON ui.board_id = bi.board_id
LEFT JOIN understanding_subsystems AS us
  ON ui.subsystem_id = us.subsystem_id
LEFT JOIN components AS c
  ON ui.component_id = c.component_id
LEFT JOIN nets AS n
  ON ui.net_id = n.net_id
LEFT JOIN v_net_display_names AS dn
  ON n.net_id = dn.net_id
LEFT JOIN component_pins AS cp
  ON ui.component_pin_id = cp.component_pin_id
LEFT JOIN components AS pc
  ON cp.component_id = pc.component_id
WHERE
  ui.status IN ('ai_draft', 'human_confirmed')
  AND NOT EXISTS (
    SELECT 1
    FROM understanding_items AS replacement
    WHERE
      replacement.supersedes_understanding_id = ui.understanding_id
      AND replacement.status IN ('ai_draft', 'human_confirmed')
  );

CREATE VIEW v_web_component_pins AS
    SELECT
      c.refdes,
      cp.component_pin_id,
      cp.pin_number,
      cp.pin_label,
      pt.connectivity_state,
      dn.canonical_name AS net_name,
      dn.canonical_name_source AS net_name_source,
      crs.refdes_sort_prefix,
      crs.refdes_sort_has_number,
      crs.refdes_sort_number,
      cps.pin_sort_text,
      cps.pin_sort_is_number,
      cps.pin_sort_number
    FROM component_pins AS cp
    INNER JOIN components AS c ON cp.component_id = c.component_id
    INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
    INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
    LEFT JOIN pin_truth AS pt ON cp.component_pin_id = pt.component_pin_id
    LEFT JOIN v_net_display_names AS dn ON pt.net_id = dn.net_id
    ORDER BY
      crs.refdes_sort_prefix ASC,
      crs.refdes_sort_has_number ASC,
      crs.refdes_sort_number ASC,
      c.refdes ASC,
      cps.pin_sort_is_number DESC,
      cps.pin_sort_number ASC,
      cps.pin_sort_text ASC;

CREATE VIEW v_web_components AS
SELECT
  c.component_id,
  c.refdes,
  c.category,
  c.family_or_type,
  c.value_text,
  c.status,
  c.component_type_id,
  COALESCE(ct.type_name, '') AS component_type_name,
  crs.refdes_sort_prefix,
  crs.refdes_sort_has_number,
  crs.refdes_sort_number,
  COALESCE(p.package_name, '') AS package_name,
  COALESCE(td.title, d.title, '') AS datasheet_title,
  COALESCE(tsa.local_path, sa.local_path, '') AS datasheet_local_path,
  COALESCE(tsa.source_url, sa.source_url, '') AS datasheet_url,
  CASE
    WHEN td.datasheet_id IS NOT NULL THEN 'component_type'
    WHEN d.datasheet_id IS NOT NULL THEN 'component'
    ELSE ''
  END AS datasheet_source_scope,
  COALESCE(
    (
      SELECT vcsp.supplier_part_number
      FROM v_component_supplier_parts AS vcsp
      WHERE
        vcsp.component_id = c.component_id
        AND vcsp.supplier_name = 'Mouser'
        AND vcsp.is_preferred = 1
      ORDER BY
        CASE vcsp.source_scope WHEN 'component' THEN 0 ELSE 1 END,
        vcsp.component_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS mouser_part_number,
  COALESCE(
    (
      SELECT vcsp.product_url
      FROM v_component_supplier_parts AS vcsp
      WHERE
        vcsp.component_id = c.component_id
        AND vcsp.supplier_name = 'Mouser'
        AND vcsp.is_preferred = 1
      ORDER BY
        CASE vcsp.source_scope WHEN 'component' THEN 0 ELSE 1 END,
        vcsp.component_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS mouser_product_url,
  COALESCE(
    (
      SELECT vcsp.supplier_part_number
      FROM v_component_supplier_parts AS vcsp
      WHERE
        vcsp.component_id = c.component_id
        AND vcsp.supplier_name = 'eBay'
        AND vcsp.is_preferred = 1
      ORDER BY
        CASE vcsp.source_scope WHEN 'component' THEN 0 ELSE 1 END,
        vcsp.component_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS ebay_part_number,
  COALESCE(
    (
      SELECT vcsp.product_url
      FROM v_component_supplier_parts AS vcsp
      WHERE
        vcsp.component_id = c.component_id
        AND vcsp.supplier_name = 'eBay'
        AND vcsp.is_preferred = 1
      ORDER BY
        CASE vcsp.source_scope WHEN 'component' THEN 0 ELSE 1 END,
        vcsp.component_supplier_part_id
      LIMIT 1
    ),
    ''
  ) AS ebay_product_url,
  (
    SELECT JSON_GROUP_ARRAY(JSON_OBJECT('title', title, 'url', url, 'notes', notes))
    FROM (
      SELECT
        csp.supplier_part_number AS title,
        csp.product_url AS url,
        csp.notes
      FROM component_supplier_parts AS csp
      INNER JOIN suppliers AS s ON s.supplier_id = csp.supplier_id
      WHERE
        csp.component_id = c.component_id
        AND s.supplier_name = 'ReActiveMicro'
      ORDER BY csp.component_supplier_part_id
    )
  ) AS shop_parts,
  COALESCE(cpo.pin1_anchor, '') AS pin1_anchor,
  COALESCE(cpo.numbering_direction, '') AS pin1_numbering_direction,
  CASE WHEN cs.component_id IS NULL THEN 0 ELSE 1 END AS is_socketed,
  cs.socket_type,
  cs.socket_mounting,
  cs.socket_pin_count,
  cs.confidence AS socket_confidence,
  cs.notes AS socket_notes,
  COUNT(cp.component_pin_id) AS pin_count,
  CASE
    WHEN COUNT(cp.component_pin_id) = 0 THEN 'no_pins'
    WHEN SUM(CASE WHEN pt.component_pin_id IS NULL THEN 1 ELSE 0 END) > 0 THEN 'needs_connections'
    ELSE 'has_connections'
  END AS knowledge_state
FROM components AS c
INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
LEFT JOIN component_types AS ct ON ct.component_type_id = c.component_type_id
LEFT JOIN packages AS p ON c.package_id = p.package_id
LEFT JOIN component_type_datasheets AS ctd
  ON ctd.component_type_id = c.component_type_id
  AND ctd.relationship = 'primary'
LEFT JOIN datasheets AS td ON td.datasheet_id = ctd.datasheet_id
LEFT JOIN source_artifacts AS tsa ON tsa.source_artifact_id = td.source_artifact_id
LEFT JOIN datasheets AS d ON c.datasheet_id = d.datasheet_id
LEFT JOIN source_artifacts AS sa ON d.source_artifact_id = sa.source_artifact_id
LEFT JOIN v_component_pin1_orientation AS cpo ON c.component_id = cpo.component_id
LEFT JOIN component_socketing AS cs ON c.component_id = cs.component_id
LEFT JOIN component_pins AS cp ON c.component_id = cp.component_id
LEFT JOIN pin_truth AS pt ON cp.component_pin_id = pt.component_pin_id
GROUP BY c.component_id
ORDER BY
  crs.refdes_sort_prefix ASC,
  crs.refdes_sort_has_number ASC,
  crs.refdes_sort_number ASC,
  c.refdes ASC;

CREATE VIEW v_web_net_participants AS
    SELECT
      dn.canonical_name,
      c.refdes,
      cp.pin_number,
      cp.pin_label,
      crs.refdes_sort_prefix,
      crs.refdes_sort_has_number,
      crs.refdes_sort_number,
      cps.pin_sort_text,
      cps.pin_sort_is_number,
      cps.pin_sort_number
    FROM pin_truth AS pt
    INNER JOIN v_net_display_names AS dn ON pt.net_id = dn.net_id
    INNER JOIN component_pins AS cp ON pt.component_pin_id = cp.component_pin_id
    INNER JOIN components AS c ON cp.component_id = c.component_id
    INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
    INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
    WHERE pt.connectivity_state = 'connected'
    ORDER BY
      dn.canonical_name ASC,
      crs.refdes_sort_prefix ASC,
      crs.refdes_sort_has_number ASC,
      crs.refdes_sort_number ASC,
      c.refdes ASC,
      cps.pin_sort_is_number DESC,
      cps.pin_sort_number ASC,
      cps.pin_sort_text ASC;

CREATE VIEW v_web_nets AS
    SELECT
      n.net_id,
      dn.canonical_name,
      dn.canonical_name_source AS name_source,
      n.explicit_name,
      dn.generated_name,
      n.base_signal,
      n.polarity,
      n.domain,
      n.net_class,
      n.status,
      RTRIM(dn.canonical_name, '0123456789') AS canonical_name_sort_prefix,
      CASE
        WHEN dn.canonical_name GLOB '*[0-9]'
          THEN CAST(
            SUBSTR(
              dn.canonical_name,
              LENGTH(RTRIM(dn.canonical_name, '0123456789')) + 1
            ) AS INTEGER
          )
        ELSE -1
      END AS canonical_name_sort_number,
      CASE
        WHEN dn.canonical_name GLOB '*[0-9]' THEN 1
        ELSE 0
      END AS canonical_name_sort_has_number,
      COUNT(pt.component_pin_id) AS participant_count
    FROM nets AS n
    INNER JOIN v_net_display_names AS dn ON n.net_id = dn.net_id
    LEFT JOIN pin_truth AS pt ON n.net_id = pt.net_id AND pt.connectivity_state = 'connected'
    GROUP BY n.net_id
    ORDER BY
      canonical_name_sort_prefix ASC,
      canonical_name_sort_has_number ASC,
      canonical_name_sort_number ASC,
      dn.canonical_name ASC;

CREATE TRIGGER enforce_trace_cut_same_net_insert
BEFORE INSERT ON pin_truth
WHEN new.connectivity_state = 'connected'
BEGIN
  SELECT RAISE(ABORT, 'trace-cut endpoints must stay on the same net')
  WHERE EXISTS (
    SELECT 1
    FROM component_pins AS new_cp
    INNER JOIN components AS c ON c.component_id = new_cp.component_id
    INNER JOIN component_pins AS other_cp
      ON other_cp.component_id = c.component_id
      AND other_cp.component_pin_id <> new.component_pin_id
    INNER JOIN pin_truth AS other_pt
      ON other_pt.component_pin_id = other_cp.component_pin_id
      AND other_pt.connectivity_state = 'connected'
    WHERE
      new_cp.component_pin_id = new.component_pin_id
      AND c.category = 'trace_cut'
      AND other_pt.net_id <> new.net_id
  );
END;

CREATE TRIGGER enforce_trace_cut_same_net_update
BEFORE UPDATE OF component_pin_id, connectivity_state, net_id ON pin_truth
WHEN new.connectivity_state = 'connected'
BEGIN
  SELECT RAISE(ABORT, 'trace-cut endpoints must stay on the same net')
  WHERE EXISTS (
    SELECT 1
    FROM component_pins AS new_cp
    INNER JOIN components AS c ON c.component_id = new_cp.component_id
    INNER JOIN component_pins AS other_cp
      ON other_cp.component_id = c.component_id
      AND other_cp.component_pin_id <> new.component_pin_id
    INNER JOIN pin_truth AS other_pt
      ON other_pt.component_pin_id = other_cp.component_pin_id
      AND other_pt.connectivity_state = 'connected'
    WHERE
      new_cp.component_pin_id = new.component_pin_id
      AND c.category = 'trace_cut'
      AND other_pt.net_id <> new.net_id
  );
END;

CREATE TRIGGER validate_bus_member_width_insert
BEFORE INSERT ON bus_members
WHEN new.bit_index IS NOT NULL
BEGIN
  SELECT RAISE(ABORT, 'bus member bit_index exceeds bus width')
  WHERE EXISTS (
    SELECT 1
    FROM buses AS b
    WHERE
      b.bus_id = new.bus_id
      AND b.width IS NOT NULL
      AND new.bit_index >= b.width
  );
END;

CREATE TRIGGER validate_bus_member_width_update
BEFORE UPDATE OF bus_id, bit_index ON bus_members
WHEN new.bit_index IS NOT NULL
BEGIN
  SELECT RAISE(ABORT, 'bus member bit_index exceeds bus width')
  WHERE EXISTS (
    SELECT 1
    FROM buses AS b
    WHERE
      b.bus_id = new.bus_id
      AND b.width IS NOT NULL
      AND new.bit_index >= b.width
  );
END;

CREATE TRIGGER validate_connector_mate_components_insert
BEFORE INSERT ON connector_mates
BEGIN
  SELECT RAISE(ABORT, 'connector mate endpoints must be connector components')
  WHERE NOT EXISTS (
    SELECT 1
    FROM components AS from_c
    INNER JOIN components AS to_c ON to_c.component_id = new.to_component_id
    WHERE
      from_c.component_id = new.from_component_id
      AND from_c.category = 'connector'
      AND to_c.category = 'connector'
  );
END;

CREATE TRIGGER validate_connector_mate_components_update
BEFORE UPDATE OF from_component_id, to_component_id ON connector_mates
BEGIN
  SELECT RAISE(ABORT, 'connector mate endpoints must be connector components')
  WHERE NOT EXISTS (
    SELECT 1
    FROM components AS from_c
    INNER JOIN components AS to_c ON to_c.component_id = new.to_component_id
    WHERE
      from_c.component_id = new.from_component_id
      AND from_c.category = 'connector'
      AND to_c.category = 'connector'
  );
END;

CREATE TRIGGER validate_connector_pin_mates_insert
BEFORE INSERT ON connector_pin_mates
BEGIN
  SELECT RAISE(ABORT, 'connector pin mates must belong to connector mate endpoints')
  WHERE NOT EXISTS (
    SELECT 1
    FROM connector_mates AS cm
    INNER JOIN component_pins AS from_pin ON from_pin.component_pin_id = new.from_component_pin_id
    INNER JOIN component_pins AS to_pin ON to_pin.component_pin_id = new.to_component_pin_id
    WHERE
      cm.connector_mate_id = new.connector_mate_id
      AND from_pin.component_id = cm.from_component_id
      AND to_pin.component_id = cm.to_component_id
  );
END;

CREATE TRIGGER validate_connector_pin_mates_update
BEFORE UPDATE OF connector_mate_id,
from_component_pin_id,
to_component_pin_id ON connector_pin_mates
BEGIN
  SELECT RAISE(ABORT, 'connector pin mates must belong to connector mate endpoints')
  WHERE NOT EXISTS (
    SELECT 1
    FROM connector_mates AS cm
    INNER JOIN component_pins AS from_pin ON from_pin.component_pin_id = new.from_component_pin_id
    INNER JOIN component_pins AS to_pin ON to_pin.component_pin_id = new.to_component_pin_id
    WHERE
      cm.connector_mate_id = new.connector_mate_id
      AND from_pin.component_id = cm.from_component_id
      AND to_pin.component_id = cm.to_component_id
  );
END;

INSERT INTO board_instances (board_id, board_key, title, description)
VALUES (1, 'twgs', 'Applied Engineering TransWarp GS', 'Apple IIgs accelerator');

INSERT INTO schema_migrations (version, description)
VALUES ('001_workbench', 'Workbench schema and views');

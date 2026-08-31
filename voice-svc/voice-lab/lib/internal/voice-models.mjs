export function toRegistryModel(row) {
  const model = {
    version: row.version,
    reference_id: row.reference_id,
    title: row.title ?? null,
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : row.created_at,
    gate: row.gate ?? null,
    battery: row.battery ?? null,
    active: row.active,
    notes: row.notes ?? null,
  };
  if (row.stress) model.stress = row.stress;
  if (row.acceptance) model.acceptance = row.acceptance;
  if (row.retired_at) model.deleted_at = row.retired_at instanceof Date ? row.retired_at.toISOString() : row.retired_at;
  return model;
}

export function toRegistryDoc(rows) {
  const emotions = {};
  for (const row of rows) (emotions[row.emotion] ??= []).push(toRegistryModel(row));
  for (const list of Object.values(emotions)) list.sort((a, b) => a.version - b.version);
  return { version: 1, emotions };
}

export function toModelRows(doc) {
  const rows = [];
  for (const [emotion, list] of Object.entries(doc?.emotions ?? {})) {
    for (const model of list ?? []) {
      if (!model?.reference_id) throw new Error(`${emotion} v${model?.version}에 reference_id가 없습니다.`);
      rows.push({
        emotion,
        version: model.version,
        reference_id: model.reference_id,
        title: model.title ?? null,
        created_at: model.created_at ?? new Date(0).toISOString(),
        active: model.active !== false,
        retired_at: model.deleted_at ?? null,
        notes: model.notes ?? null,
        gate: model.gate ?? null,
        stress: model.stress ?? null,
        battery: model.battery ?? null,
        acceptance: model.acceptance ?? null,
      });
    }
  }
  return rows;
}

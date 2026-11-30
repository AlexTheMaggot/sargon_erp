export const chemicalMixerDischarges = {
  moduleCode: 'chemical-mixer-discharges',
  path: '/processing/chemical-mixer-discharges',
  label: 'Выгрузка из химического миксера',
  description: 'Раздельный учёт выгрузки воды и мусора из химического миксера.',
  mixerLabel: 'Химический миксер',
  chooseMixer: 'Выберите химический миксер',
  noMixers: 'Нет активных химических миксеров.',
  types: {
    water: { label: 'Выгрузка воды', unit: 'л' },
    waste: { label: 'Выгрузка асфальтина', unit: 'кг' },
  },
}

export const sandMixerDischarges = {
  moduleCode: 'sand-mixer-discharges',
  path: '/processing/sand-mixer-discharges',
  label: 'Выгрузка мусора из песочного миксера',
  description: 'Записать вес мусора, выгруженного из песочного миксера.',
  mixerLabel: 'Песочный миксер',
  chooseMixer: 'Выберите песочный миксер',
  noMixers: 'Нет активных песочных миксеров.',
  types: { waste: { label: 'Мусор', unit: 'кг' } },
}

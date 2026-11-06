import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isTrainingMetric } from '../src/training-metrics.ts'

test('training metrics remain compatible with existing and explicit phase logs', () => {
  assert.equal(isTrainingMetric({ step: 1000, loss: .5 }), true)
  assert.equal(isTrainingMetric({ phase: 'training', step: 1000, loss: .5 }), true)
})
test('validation probes must not alter the training curve or latest training step', () => {
  const training = { step: 1000, loss: .8 }
  const probe = { phase: 'validation_probe', step: 1000, loss: .3 }
  assert.deepEqual([training, probe].filter(isTrainingMetric), [training])
})
test('non-metric and non-finite records are excluded', () => {
  for (const value of [null, 'text', { loss: .5 }, { step: 1, loss: Infinity }, { step: NaN, loss: .5 }]) {
    assert.equal(isTrainingMetric(value), false)
  }
})

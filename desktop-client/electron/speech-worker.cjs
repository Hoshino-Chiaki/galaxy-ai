const path = require('node:path')
const { parentPort, workerData } = require('node:worker_threads')
const { OnlineRecognizer } = require('sherpa-onnx-node')

const { modelDirectory } = workerData
const sampleRate = 16000
const recognizer = new OnlineRecognizer({
  featConfig: { sampleRate, featureDim: 80 },
  modelConfig: {
    transducer: {
      encoder: path.join(modelDirectory, 'encoder.int8.onnx'),
      decoder: path.join(modelDirectory, 'decoder.onnx'),
      joiner: path.join(modelDirectory, 'joiner.int8.onnx'),
    },
    tokens: path.join(modelDirectory, 'tokens.txt'),
    numThreads: 2,
    provider: 'cpu',
    debug: 0,
  },
  decodingMethod: 'greedy_search',
  enableEndpoint: false,
})
const stream = recognizer.createStream()

function decode() {
  while (recognizer.isReady(stream)) recognizer.decode(stream)
  return recognizer.getResult(stream).text.trim()
}

parentPort.on('message', ({ type, samples }) => {
  if (type === 'append') {
    stream.acceptWaveform({ sampleRate, samples })
    parentPort.postMessage({ type: 'partial', text: decode() })
  } else if (type === 'stop') {
    stream.acceptWaveform({ sampleRate, samples: new Float32Array(sampleRate) })
    stream.inputFinished()
    parentPort.postMessage({ type: 'final', text: decode() })
    parentPort.close()
  }
})
parentPort.postMessage({ type: 'ready' })

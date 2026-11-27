<template>
  <div ref="host" class="code-editor" />
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { basicSetup } from 'codemirror'
import { EditorView } from '@codemirror/view'
import { python } from '@codemirror/lang-python'
import { json } from '@codemirror/lang-json'

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: 'python' },
})
const emit = defineEmits(['update:modelValue'])
const host = ref(null)
let view = null
let applying = false

function languageExtension() {
  return props.language === 'json' ? json() : python()
}

function createView() {
  view = new EditorView({
    parent: host.value,
    doc: props.modelValue || '',
    extensions: [
      basicSetup,
      languageExtension(),
      EditorView.lineWrapping,
      EditorView.updateListener.of((update) => {
        if (!update.docChanged || applying) return
        emit('update:modelValue', update.state.doc.toString())
      }),
    ],
  })
}

onMounted(createView)
onBeforeUnmount(() => view?.destroy())

watch(
  () => props.modelValue,
  (value) => {
    if (!view) return
    const current = view.state.doc.toString()
    if (current === (value || '')) return
    applying = true
    view.dispatch({ changes: { from: 0, to: current.length, insert: value || '' } })
    applying = false
  },
)

watch(
  () => props.language,
  () => {
    if (!view) return
    const current = view.state.doc.toString()
    view.destroy()
    view = new EditorView({
      parent: host.value,
      doc: current,
      extensions: [
        basicSetup,
        languageExtension(),
        EditorView.lineWrapping,
        EditorView.updateListener.of((update) => {
          if (!update.docChanged) return
          emit('update:modelValue', update.state.doc.toString())
        }),
      ],
    })
  },
)
</script>

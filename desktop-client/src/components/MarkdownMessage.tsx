import { memo, useEffect, useMemo, useRef, useState, type ComponentProps } from 'react'
import { Check, Copy } from 'lucide-react'
import { Streamdown } from 'streamdown'
import { code } from '@streamdown/code'
import { cjk } from '@streamdown/cjk'
import 'streamdown/styles.css'
import './message-results.css'
import { copyText } from '../clipboard'

const MANUAL_LINK_RE = /^\/api\/v1\/galaxy-cli\/manual\/([a-z][a-z0-9._-]{0,95})(?:\.md)?$/
const GRAPHEMES_PER_TICK = 3

function createMessageComponents(
  onManualToolLink?: (toolName: string) => boolean,
  knownManualTools?: ReadonlySet<string>,
) {
  function MessageLink({ href, children }: ComponentProps<'a'>) {
    if (href && onManualToolLink) {
      const match = MANUAL_LINK_RE.exec(href)
      if (match && !match[1].includes('..') && !match[1].endsWith('.')) {
        const toolName = match[1]
        if (!knownManualTools || knownManualTools.has(toolName)) {
          return <a href={`#manual-${toolName}`} title={`查看 ${toolName} 说明书`} onClick={event => {
            event.preventDefault()
            onManualToolLink(toolName)
          }}>{children}</a>
        }
      }
    }
    const safe = href && /^https?:\/\//i.test(href)
    return safe ? <a href={href} title={href} onClick={event => {
      event.preventDefault()
      void window.desktop?.openExternal(href).catch(() => {})
    }}>{children}</a> : <span>{children}</span>
  }

  return {
    a: MessageLink,
    img: ({ alt }: ComponentProps<'img'>) => <span className="message-image-placeholder">[图片{alt ? `：${alt}` : ''}]</span>,
    table: ({ children }: ComponentProps<'table'>) => <div className="markdown-table-scroll"><table>{children}</table></div>,
  }
}

export default memo(function MarkdownMessage({
  content,
  progressive = false,
  onRevealProgress,
  showCopy = true,
  onManualToolLink,
  knownManualTools,
}: {
  content: string
  progressive?: boolean
  onRevealProgress?: () => void
  showCopy?: boolean
  onManualToolLink?: (toolName: string) => boolean
  knownManualTools?: ReadonlySet<string>
}) {
  const components = useMemo(
    () => createMessageComponents(onManualToolLink, knownManualTools),
    [onManualToolLink, knownManualTools],
  )
  const [visibleLength, setVisibleLength] = useState(progressive ? 0 : content.length)
  useEffect(() => {
    if (!progressive) { setVisibleLength(content.length); return }
    setVisibleLength(0)
    const characters = new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(content)[Symbol.iterator]()
    const timer = setInterval(() => {
      let nextLength = 0
      for (let i = 0; i < GRAPHEMES_PER_TICK; i++) {
        const next = characters.next()
        if (next.done) break
        nextLength = next.value.index + next.value.segment.length
      }
      if (nextLength) setVisibleLength(nextLength)
      if (!nextLength || nextLength === content.length) clearInterval(timer)
    }, 20)
    return () => clearInterval(timer)
  }, [content, progressive])
  const visibleContent = progressive ? content.slice(0, visibleLength) : content
  const revealing = progressive && visibleLength < content.length
  useEffect(() => { if (progressive) onRevealProgress?.() }, [visibleLength, progressive, onRevealProgress])
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => () => { if (copiedTimer.current) clearTimeout(copiedTimer.current) }, [])
  async function copy() {
    if (copiedTimer.current) clearTimeout(copiedTimer.current)
    setCopyError(false)
    try {
      await copyText(content)
      setCopied(true)
      copiedTimer.current = setTimeout(() => setCopied(false), 1800)
    } catch { setCopied(false); setCopyError(true) }
  }
  return <div className="assistant-response">
    <Streamdown className="message-text markdown-message" mode={revealing ? 'streaming' : 'static'} isAnimating={revealing} skipHtml controls={false}
      plugins={{ code, cjk }} components={components} shikiTheme={['github-light', 'github-dark']}>
      {visibleContent}
    </Streamdown>
    {showCopy && !revealing && !!content.trim() && <button type="button" className="copy-response" onClick={() => { void copy() }} aria-label={copied ? '已复制回复' : copyError ? '复制失败，点击重试' : '复制回复'}>
      {copied ? <Check size={13} /> : <Copy size={13} />}<span role="status">{copied ? '已复制' : copyError ? '复制失败，点击重试' : '复制'}</span>
    </button>}
  </div>
})

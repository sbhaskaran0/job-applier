import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import { EditorContent, useEditor, useEditorState } from '@tiptap/react'
import type { Editor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Link from '@tiptap/extension-link'
import { Markdown } from 'tiptap-markdown'
import {
  agoHours, createDocument, documentAssistUrl, documentUrl, fetchDocument, fetchDocuments,
  saveDocument, uploadFile,
} from '../api'
import type { AssistSource, DocumentFile, ResumeStatus } from '../types'
import { AssistBanner, SparkleButton, SparkleIcon, useAgentAssist } from './AgentAssist'
import ResumePage, { ConflictNotice, SaveIndicator, useGuardedSave } from './ResumePage'

/* Documents: the profile's context/ files (what the agent knows about the
   user) plus the resume.txt master copy. .md opens in TipTap with a raw
   Markdown toggle, .txt in a plain textarea, .pdf in a view-only frame. */

type ResumeRow = ResumeStatus & { name: string; exists: boolean; mtime: number | null }
type Group = DocumentFile['group']

const GROUPS: { name: Group; fmt: string; meta: string }[] = [
  { name: 'About you', fmt: 'Markdown', meta: 'used for letters and long answers' },
  { name: 'Past answers', fmt: 'Plain text', meta: 'matched when a form asks something similar' },
  { name: 'Examples and samples', fmt: 'PDF · view only', meta: 'voice and style sample' },
]
const DOC_SOURCES: AssistSource[] = ['background', 'stories', 'template', 'voice']
const DOC_DEFAULT_SOURCES: AssistSource[] = ['background', 'stories']
const QUICK_BLANK = [
  'Draft a why-this-company template from my past answers',
  'Outline my operating style',
  'Turn my strongest past answer into a story',
]
const QUICK_EDIT = [
  'Add a story from my past answers',
  'Tighten every bullet',
  'Remove dashes and parentheticals',
]

// Same hygiene as the server's POST /documents, so the name shown is the name saved.
function cleanDocName(raw: string): string {
  const base = raw.trim().split(/[\\/]/).pop() ?? ''
  const stem = base.replace(/\.md$/i, '').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60)
  return `${stem || 'untitled'}.md`
}

function sizeLabel(n: number) {
  return n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`
}
const edited = (mtime: number) => agoHours((Date.now() / 1000 - mtime) / 3600)

// Markdown the TipTap schema cannot keep (tables, raw HTML) would be rewritten
// on the first visual edit, so such files open in the raw Markdown view.
const UNSUPPORTED_MD = /^\s*\|.*\|\s*$|<\/?[a-z][^>]*>/im

const PROSE_CSS = `
.dw-prose{outline:none;min-height:420px;font-size:14.5px;line-height:1.6;color:var(--text-2)}
.dw-prose>*:first-child{margin-top:0}
.dw-prose h1{font-family:'Newsreader',serif;font-size:28px;font-weight:600;letter-spacing:-.015em;line-height:1.25;color:var(--ink);margin:0 0 12px}
.dw-prose h2{font-family:'Newsreader',serif;font-size:19px;font-weight:600;line-height:1.3;color:var(--ink);margin:20px 0 6px}
.dw-prose h3{font-size:15px;font-weight:700;color:var(--ink);margin:16px 0 4px}
.dw-prose p{margin:0 0 10px}
.dw-prose ul,.dw-prose ol{padding-left:22px;margin:0 0 10px}
.dw-prose li p{margin:0 0 3px}
.dw-prose a{color:var(--clay-text);text-decoration:underline}
.dw-prose blockquote{border-left:3px solid var(--border-3);margin:0 0 10px;padding-left:12px;color:var(--text-3)}
.dw-prose code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--chip);padding:1px 4px;border-radius:4px;font-size:13px}
.dw-prose pre{background:var(--chip);padding:10px 12px;border-radius:8px;overflow:auto}
.dw-prose pre code{background:none;padding:0}
.dw-prose hr{border:none;border-top:1px solid var(--border-2);margin:16px 0}
.dw-prose[contenteditable=false]{cursor:default}
.dw-tb{min-width:30px;height:30px;border:none;border-radius:7px;background:transparent;color:var(--text-2);cursor:pointer;font-size:13px;font-weight:700;display:inline-flex;align-items:center;justify-content:center;padding:0 7px;font-family:inherit}
.dw-tb:hover{background:var(--chip)}
.dw-tb.on{background:var(--accent-soft);color:var(--clay-text)}
.dw-tb:disabled{opacity:.45;cursor:not-allowed}
.dw-file{display:flex;align-items:center;gap:9px;width:100%;padding:7px 10px;border:none;border-radius:9px;background:transparent;cursor:pointer;text-align:left;color:var(--text-2);font-size:13px;font-family:inherit}
.dw-file:hover{background:var(--chip)}
.dw-file.on{background:var(--row-selected);color:var(--ink);font-weight:600}
.dw-qchip{font-size:12px;color:var(--text-2);background:var(--chip);border:1px solid var(--border-2);padding:4px 10px;border-radius:20px;cursor:pointer;font-weight:500;text-align:left;font-family:inherit;display:inline-flex;align-items:center;gap:5px}
`

/* ------------------------------------------------------------------------ */

// A new document keeps kind 'new' after its first save (with its on-disk name)
// so the editor stays mounted while the file list catches up.
type Selection = { kind: 'file'; name: string } | { kind: 'new'; name?: string }
interface DocEditorHandle {
  /** Save pending edits before leaving. Resolves to null when it's safe to
   *  leave, or a reason to stay (conflict, unreviewed agent edit, ...). */
  leave: () => Promise<string | null>
}

export default function DocumentsPage({ onRegenerateResume, chatBusy }: {
  onRegenerateResume: () => void; chatBusy: boolean
}) {
  const [view, setView] = useState<'docs' | 'resume'>('docs')
  const [files, setFiles] = useState<DocumentFile[]>([])
  const [resume, setResume] = useState<ResumeRow | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [listError, setListError] = useState('')
  const [sel, setSel] = useState<Selection | null>(null)
  const [editorKey, setEditorKey] = useState(0)   // remounts the editor on a new selection
  const [blocked, setBlocked] = useState('')
  const [query, setQuery] = useState('')
  const [uploading, setUploading] = useState(false)
  const editorRef = useRef<DocEditorHandle>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  const refresh = useCallback(async () => {
    try {
      const r = await fetchDocuments()
      setFiles(r.files); setResume(r.resume); setListError('')
      return r.files
    } catch (e) {
      setListError((e as Error).message)
      return null
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    refresh().then((fs) => {
      if (!fs?.length) return
      const first = fs.find((f) => f.name === 'background.md') ?? fs.find((f) => f.ext === 'md') ?? fs[0]
      setSel((s) => s ?? { kind: 'file', name: first.name })
    })
  }, [refresh])

  async function canLeave(): Promise<boolean> {
    const reason = await (editorRef.current?.leave() ?? Promise.resolve(null))
    setBlocked(reason ?? '')
    return !reason
  }
  async function pick(name: string) {
    if (sel?.kind === 'file' && sel.name === name) return
    if (!(await canLeave())) return
    setSel({ kind: 'file', name }); setEditorKey((k) => k + 1)
  }
  async function newDoc() {
    if (!(await canLeave())) return
    setSel({ kind: 'new' }); setEditorKey((k) => k + 1)
  }
  async function openResume() {
    if (!(await canLeave())) return
    setView('resume')
  }
  async function onUpload(file: File) {
    if (files.some((f) => f.name === file.name)
        && !window.confirm(`${file.name} already exists in your documents. Replace it?`)) return
    if (!(await canLeave())) return
    setUploading(true)
    try {
      await uploadFile('context', file)
      const fs = await refresh()
      if (fs?.some((f) => f.name === file.name)) { setSel({ kind: 'file', name: file.name }); setEditorKey((k) => k + 1) }
    } catch (e) {
      setListError(`Could not add ${file.name}: ${(e as Error).message}`)
    } finally {
      setUploading(false)
    }
  }

  if (view === 'resume') {
    return (
      <ResumePage onBack={() => { setView('docs'); void refresh() }}
        onRegenerate={onRegenerateResume} chatBusy={chatBusy} />
    )
  }

  const q = query.trim().toLowerCase()
  const selectedFile = sel?.kind === 'file' ? files.find((f) => f.name === sel.name) ?? null : null

  return (
    <div style={{ flex: 1, minHeight: 0, height: '100%', display: 'flex', flexDirection: 'column' }}>
      <style>{PROSE_CSS}</style>
      <header className="page-header" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: 260 }}>
          <h1>Documents</h1>
          <p>What the agent knows about you. Edits save straight to your profile's context folder.</p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, background: 'var(--bg-card)', border: '1px solid var(--border-3)',
          borderRadius: 9, padding: '7px 11px', width: 240 }}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--text-4)" strokeWidth="2.2"
            strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
          <input aria-label="Search documents" placeholder="Search documents" value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ flex: 1, minWidth: 0, border: 'none', outline: 'none', background: 'transparent', fontSize: 13,
              color: 'var(--ink)', fontFamily: 'inherit' }} />
        </div>
        <input ref={fileInput} type="file" accept=".md,.txt,.pdf" hidden
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void onUpload(f) }} />
        <button type="button" className="btn-soft" onClick={() => fileInput.current?.click()} disabled={uploading}>
          {uploading ? 'Adding…' : 'Add file'}
        </button>
        <button type="button" className="btn-primary" onClick={() => void newDoc()}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
            strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
          New document
        </button>
      </header>

      <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
        <nav aria-label="Files" style={{ width: 300, flex: 'none', borderRight: '1px solid var(--border-1)', background: 'var(--bg-rail)',
          overflowY: 'auto', padding: '6px 10px 16px' }}>
          <GroupHeading label="Resume">
            <span className="tag" style={{ background: 'var(--sage-soft)', color: 'var(--sage-text)' }}>MASTER</span>
          </GroupHeading>
          <button type="button" className="dw-file" onClick={() => void openResume()}>
            <FileIcon ext="resume" />
            <span style={{ flex: 1, minWidth: 0 }}>resume.txt</span>
            {resume && (
              <span style={{ fontSize: 11, color: resume.pdf_stale ? 'var(--amber-text)' : 'var(--text-4)', fontWeight: resume.pdf_stale ? 600 : 400 }}>
                {!resume.exists ? 'not created' : resume.pdf_stale ? 'PDF out of date' : 'PDF up to date'}
              </span>
            )}
          </button>

          {sel?.kind === 'new' && !sel.name && (
            <>
              <GroupHeading label="New" />
              <button type="button" className="dw-file on" aria-current="true">
                <FileIcon ext="md" />
                <span style={{ flex: 1, minWidth: 0 }}>Untitled document</span>
                <span className="tag" style={{ background: 'var(--accent-soft)', color: 'var(--clay-text)' }}>NEW</span>
              </button>
            </>
          )}

          {GROUPS.map((g) => {
            const list = files.filter((f) => f.group === g.name && (!q || f.name.toLowerCase().includes(q)))
            if (!list.length && q) return null
            return (
              <div key={g.name}>
                <GroupHeading label={g.name}>
                  <span style={{ marginLeft: 'auto', fontWeight: 600, letterSpacing: 0, textTransform: 'none', color: 'var(--text-5)' }}>{g.fmt}</span>
                </GroupHeading>
                {list.length === 0 && (
                  <div style={{ fontSize: 12, color: 'var(--text-5)', padding: '2px 10px 6px' }}>None yet</div>
                )}
                {list.map((f) => {
                  const on = sel?.name === f.name
                  return (
                    <button key={f.name} type="button" className={`dw-file${on ? ' on' : ''}`}
                      aria-current={on ? 'true' : undefined} onClick={() => void pick(f.name)} title={f.name}>
                      <FileIcon ext={f.ext} />
                      <span style={{ flex: 1, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.name}</span>
                    </button>
                  )
                })}
              </div>
            )
          })}
          {listError && <div role="alert" style={{ fontSize: 12, color: 'var(--clay-text)', padding: '10px' }}>{listError}</div>}
        </nav>

        <section style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
          {blocked && (
            <div role="alert" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 28px', background: 'var(--amber-soft)',
              borderBottom: '1px solid var(--amber-border)', fontSize: 12.5, color: 'var(--text-2)' }}>
              <span style={{ flex: 1 }}>{blocked}</span>
              <button type="button" className="linkbtn" onClick={() => setBlocked('')} style={{ color: 'var(--text-3)' }}>Dismiss</button>
            </div>
          )}
          {sel?.kind === 'new' ? (
            <DocEditor key={editorKey} ref={editorRef} isNew name="untitled.md" ext="md" meta=""
              onSaved={(name) => { void refresh(); setSel({ kind: 'new', name }) }} />
          ) : selectedFile ? (
            selectedFile.ext === 'pdf' ? (
              <PdfView file={selectedFile} />
            ) : (
              <DocEditor key={editorKey} ref={editorRef} isNew={false} name={selectedFile.name} ext={selectedFile.ext}
                meta={`${GROUPS.find((g) => g.name === selectedFile.group)?.fmt ?? ''} · edited ${edited(selectedFile.mtime)} · ${sizeLabel(selectedFile.size)} · ${GROUPS.find((g) => g.name === selectedFile.group)?.meta ?? ''}`}
                onSaved={() => { void refresh() }} />
            )
          ) : (
            <div style={{ margin: 'auto', textAlign: 'center', maxWidth: 360, color: 'var(--text-3)', fontSize: 13.5, lineHeight: 1.5 }}>
              {!loaded ? 'Loading…' : files.length
                ? 'Pick a document on the left.'
                : 'No documents yet. Start one with New document, or add a file you already have.'}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

function GroupHeading({ label, children }: { label: string; children?: React.ReactNode }) {
  return (
    <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', color: 'var(--text-4)',
      padding: '14px 10px 6px', display: 'flex', alignItems: 'center', gap: 8 }}>
      {label}{children}
    </div>
  )
}

function FileIcon({ ext }: { ext: string }) {
  const color = ext === 'pdf' ? 'var(--purple)' : ext === 'txt' ? 'var(--amber)' : ext === 'resume' ? 'var(--sage)' : 'var(--clay)'
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      {ext === 'pdf' ? <><path d="M14 3v5h5" /><rect x="9" y="12" width="6" height="5" rx="1" /></>
        : ext === 'resume' ? <path d="M14 3v5h5" />
        : <path d="M14 3v5h5M9 13h6M9 17h4" />}
    </svg>
  )
}

/* ------------------------------------------------------------------------ */

function PdfView({ file }: { file: DocumentFile }) {
  const url = documentUrl(file.name)
  return (
    <>
      <div style={{ padding: '14px 28px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 12 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 15, fontWeight: 600 }}>{file.name}</div>
          <div style={{ fontSize: 12, color: 'var(--text-4)', marginTop: 2 }}>
            PDF · added {edited(file.mtime)} · {sizeLabel(file.size)} · voice and style sample
          </div>
        </div>
        <span className="tag" style={{ marginLeft: 'auto', background: 'var(--purple-soft)', color: 'var(--purple-text)', fontSize: 11, padding: '3px 9px' }}>
          VIEW ONLY
        </span>
      </div>
      <div style={{ padding: '8px 28px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 10,
        background: 'var(--bg-rail)', fontSize: 12.5, color: 'var(--text-3)' }}>
        <span>Read by the agent as a voice and style sample. Not editable here.</span>
        <a className="btn-soft" href={url} target="_blank" rel="noreferrer"
          style={{ marginLeft: 'auto', padding: '6px 11px', fontSize: 12, textDecoration: 'none' }}>Open in new tab</a>
      </div>
      <div style={{ flex: 1, minHeight: 0, padding: 20, background: 'var(--paper-stage)', display: 'flex' }}>
        <iframe key={url} src={url} title={`${file.name} (view only)`}
          style={{ flex: 1, width: '100%', border: 'none', borderRadius: 4, background: '#fffdf8' }} />
      </div>
    </>
  )
}

/* ------------------------------------------------------------------------ */

interface DocEditorProps {
  isNew: boolean
  name: string
  ext: 'md' | 'txt' | 'pdf'
  meta: string
  /** Called after each successful save with the on-disk name. */
  onSaved: (name: string) => void
}

const DocEditor = forwardRef<DocEditorHandle, DocEditorProps>(function DocEditor(
  { isNew, name: initialName, ext, meta, onSaved }, ref,
) {
  // A new document is created on disk at its first save (POST, then PUT), so the
  // filename stays editable until then. Renaming afterwards isn't supported.
  const [draftName, setDraftName] = useState(initialName)
  const [created, setCreated] = useState<string | null>(isNew ? null : initialName)
  const createdRef = useRef(created)
  const draftNameRef = useRef(draftName)
  draftNameRef.current = draftName
  const [loading, setLoading] = useState(!isNew)
  const [loadError, setLoadError] = useState('')
  const [mode, setMode] = useState<'write' | 'markdown'>('write')
  const [rawOnly, setRawOnly] = useState(false)
  const isMd = ext === 'md'

  const getTextRef = useRef<() => string>(() => '')
  const fileName = created ?? cleanDocName(draftName)
  const assist = useAgentAssist({
    url: documentAssistUrl(fileName), target: { document: true }, getText: () => getTextRef.current(),
  })
  const assistBusy = assist.state === 'streaming' || assist.state === 'done'

  const onSavedRef = useRef(onSaved)
  onSavedRef.current = onSaved
  const doc = useGuardedSave({
    autosave: !assistBusy,
    save: async (content, base) => {
      let target = createdRef.current
      if (!target) {
        const c = await createDocument(cleanDocName(draftNameRef.current), 'About you')
        target = createdRef.current = c.name
        setCreated(c.name)
        base = c.mtime
      }
      const r = await saveDocument(target, content, base)
      onSavedRef.current(target)
      return r
    },
  })
  const { load, edit, getText } = doc
  getTextRef.current = getText

  useEffect(() => {
    if (isNew) return
    let cancelled = false
    fetchDocument(initialName)
      .then((r) => {
        if (cancelled) return
        load(r.content, r.mtime)
        if (ext === 'md' && UNSUPPORTED_MD.test(r.content)) { setRawOnly(true); setMode('markdown') }
      })
      .catch((e) => { if (!cancelled) setLoadError((e as Error).message) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [isNew, initialName, ext, load])

  // Agent edit lifecycle: remember the text before it, apply the result as an
  // unsaved edit on done; Keep saves it, Undo puts the old text back.
  const beforeRef = useRef('')
  const appliedRef = useRef<unknown>(null)
  useEffect(() => {
    if (assist.state === 'streaming') beforeRef.current = getText()
    if (assist.state === 'done' && assist.result && appliedRef.current !== assist.result) {
      appliedRef.current = assist.result
      edit(assist.result.content ?? assist.result.text)
    }
  }, [assist.state, assist.result, edit, getText])

  const keep = () => { assist.clear(); void doc.flush() }
  const undo = () => { doc.edit(beforeRef.current); assist.clear() }

  const onEdit = (t: string) => {
    if (assist.state === 'streaming') return
    if (assist.state === 'done') assist.clear()   // editing on top of the agent's text keeps it
    doc.edit(t)
  }

  useImperativeHandle(ref, () => ({
    leave: async () => {
      if (assist.state === 'streaming') return 'The agent is still writing in this document. Stop it or wait for it to finish first.'
      if (assist.state === 'done') return 'Keep or undo the agent\'s edit before leaving this document.'
      if (await doc.flush()) return null
      return doc.hasConflict()
        ? 'This document changed on disk. Choose Reload theirs or Keep mine before switching.'
        : 'This document could not be saved. Retry the save (or copy your text) before switching.'
    },
  }), [assist.state, doc])

  const streaming = assist.state === 'streaming'
  const shown = streaming && assist.preview ? assist.preview : doc.text
  const blank = !shown.trim()
  const readOnly = streaming || loading || !!loadError

  const sparkle = (
    <SparkleButton assist={assist}
      quickPrompts={blank ? QUICK_BLANK : QUICK_EDIT} defaultSources={DOC_DEFAULT_SOURCES}
      availableSources={DOC_SOURCES} disabled={loading || !!loadError || doc.status === 'conflict'}
      title={blank ? 'Draft this document with the agent' : 'Edit with the agent'} defaultOpen={isNew} />
  )

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}
      onKeyDown={(e) => { if (e.key === 's' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void doc.flush() } }}>
      <div style={{ padding: '14px 28px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        {isNew && !created ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <label htmlFor="dw-fname" style={visuallyHidden}>File name</label>
            <input id="dw-fname" className="mono" value={draftName} onChange={(e) => setDraftName(e.target.value)}
              onBlur={() => setDraftName((n) => cleanDocName(n))}
              style={{ width: 230, border: '1px solid var(--border-3)', background: 'var(--bg-card)', borderRadius: 8,
                padding: '6px 9px', fontSize: 13, color: 'var(--ink)', outline: 'none' }} />
            <span style={{ fontSize: 12, color: 'var(--text-4)' }}>in</span>
            <label htmlFor="dw-folder" style={visuallyHidden}>Folder</label>
            <select id="dw-folder" value="About you" onChange={() => {}}
              title="New documents are Markdown and live with About you"
              style={{ border: '1px solid var(--border-3)', background: 'var(--bg-card)', borderRadius: 8, padding: '6px 9px',
                fontSize: 13, color: 'var(--ink)', fontFamily: 'inherit' }}>
              <option value="About you">About you · context/</option>
            </select>
            <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>Created on first save; the name is fixed after that.</span>
          </div>
        ) : (
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 15, fontWeight: 600 }}>{created ?? initialName}</div>
            <div style={{ fontSize: 12, color: 'var(--text-4)', marginTop: 2 }}>
              {meta || 'Markdown · new document · used for letters and long answers'}
            </div>
          </div>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10 }}>
          {isNew && !created && !doc.text.trim()
            ? <span style={{ fontSize: 12, color: 'var(--text-4)' }}>Not saved yet</span>
            : <SaveIndicator status={doc.status} error={doc.error} onSave={() => { void doc.flush() }} />}
          {isMd && (
            <div role="group" aria-label="View" style={{ display: 'flex', background: 'var(--chip)', border: '1px solid var(--border-2)',
              borderRadius: 9, padding: 2 }}>
              <button type="button" className={`seg${mode === 'write' ? ' on' : ''}`} onClick={() => setMode('write')}
                aria-pressed={mode === 'write'}>Write</button>
              <button type="button" className={`seg${mode === 'markdown' ? ' on' : ''}`} onClick={() => setMode('markdown')}
                aria-pressed={mode === 'markdown'}>Markdown</button>
            </div>
          )}
        </div>
      </div>

      {isMd && (
        <MdSurface value={shown} onChange={onEdit} readOnly={readOnly} mode={mode} loading={loading}
          rawOnly={rawOnly} blank={blank} streaming={streaming}
          header={<>
            {sparkle}
            {doc.conflict && <ConflictNotice name={fileName} conflict={doc.conflict}
              onReloadTheirs={doc.reloadTheirs} onKeepMine={doc.keepMine} />}
            <AssistBanner assist={assist} onUndo={undo} onKeep={keep} />
            {loadError && <div role="alert" style={{ fontSize: 13, color: 'var(--clay-text)', marginBottom: 12 }}>Could not open {initialName}: {loadError}</div>}
            {doc.status === 'error' && <div role="alert" style={{ fontSize: 12.5, color: 'var(--clay-text)', marginBottom: 12 }}>Could not save: {doc.error}</div>}
          </>}
          footer={blank && !streaming && !loading && !loadError ? (
            <div style={{ marginTop: 26, padding: 16, border: '1px dashed var(--border-4)', borderRadius: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ fontSize: 13, color: 'var(--text-3)' }}>
                Start typing, or have the agent draft it. It can pull from your stories, background and past answers.
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {QUICK_BLANK.map((qp) => (
                  <button key={qp} type="button" className="dw-qchip" onClick={() => assist.run(qp, DOC_DEFAULT_SOURCES)}>
                    <span style={{ color: 'var(--clay-text)', display: 'inline-flex' }}><SparkleIcon size={13} /></span>{qp}
                  </button>
                ))}
              </div>
            </div>
          ) : null} />
      )}

      {ext === 'txt' && (
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '24px 28px 40px' }}>
          <div style={{ position: 'relative', maxWidth: 760, margin: '0 auto', background: 'var(--bg-card)', border: '1px solid var(--border-1)',
            borderRadius: 12, padding: '28px 56px 34px 36px', minHeight: 420 }}>
            {sparkle}
            {doc.conflict && <ConflictNotice name={fileName} conflict={doc.conflict}
              onReloadTheirs={doc.reloadTheirs} onKeepMine={doc.keepMine} />}
            <AssistBanner assist={assist} onUndo={undo} onKeep={keep} />
            {loadError && <div role="alert" style={{ fontSize: 13, color: 'var(--clay-text)', marginBottom: 12 }}>Could not open {initialName}: {loadError}</div>}
            {doc.status === 'error' && <div role="alert" style={{ fontSize: 12.5, color: 'var(--clay-text)', marginBottom: 12 }}>Could not save: {doc.error}</div>}
            <div style={{ fontSize: 12, color: 'var(--text-4)', marginBottom: 10 }}>
              Plain text, no formatting. The agent reuses this when a form asks a similar question.
            </div>
            <textarea className="serif" aria-label={initialName} value={loading ? 'Loading…' : shown} readOnly={readOnly}
              onChange={(e) => onEdit(e.target.value)}
              style={{ display: 'block', width: '100%', boxSizing: 'border-box', minHeight: 380, border: 'none',
                background: streaming ? 'var(--accent-soft)' : 'transparent', color: 'var(--ink)', fontSize: 16,
                lineHeight: 1.65, padding: 0, outline: 'none', resize: 'vertical', borderRadius: 4 }} />
          </div>
        </div>
      )}
    </div>
  )
})

const visuallyHidden: React.CSSProperties = {
  position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap',
}

/* ------------------------------------------------------------------------ */

// The serializer drops the trailing newline; files keep one.
const getMarkdown = (e: Editor): string => {
  const md = (e.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
  return md.trim() ? md.replace(/\n*$/, '\n') : ''
}

/** The .md surface: TipTap (Write) or the raw source (Markdown). The editor
 *  stays mounted in Markdown view so switching back reflects raw edits. */
function MdSurface({ value, onChange, readOnly, mode, loading, rawOnly, blank, streaming, header, footer }: {
  value: string; onChange: (md: string) => void; readOnly: boolean; mode: 'write' | 'markdown'
  loading: boolean; rawOnly: boolean; blank: boolean; streaming: boolean
  header: React.ReactNode; footer: React.ReactNode
}) {
  const lastRef = useRef(value)          // the markdown the editor currently holds
  const onChangeRef = useRef(onChange)
  onChangeRef.current = onChange
  const extensions = useMemo(() => [
    StarterKit.configure({ link: false }),
    Link.configure({ openOnClick: false, autolink: true, defaultProtocol: 'https' }),
    Markdown.configure({ html: false, tightLists: true, linkify: true, transformPastedText: true, transformCopiedText: true }),
  ], [])
  const editor = useEditor({
    extensions,
    content: value,
    editable: !readOnly,
    editorProps: { attributes: { class: 'dw-prose', 'aria-label': 'Document', role: 'textbox', 'aria-multiline': 'true' } },
    // Only user edits reach onChange: a file that's opened and never touched is
    // never re-serialised, so it can't be reformatted behind the user's back.
    onUpdate: ({ editor: e }) => {
      const md = getMarkdown(e)
      lastRef.current = md
      onChangeRef.current(md)
    },
  })

  useEffect(() => {
    if (!editor || value === lastRef.current) return
    lastRef.current = value
    editor.commands.setContent(value, { emitUpdate: false })
  }, [editor, value])
  useEffect(() => { editor?.setEditable(!readOnly, false) }, [editor, readOnly])

  const showEditor = mode === 'write'
  return (
    <>
      {showEditor && <Toolbar editor={editor} disabled={readOnly} />}
      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '24px 28px 40px' }}>
        <div style={{ position: 'relative', maxWidth: 760, margin: '0 auto', background: 'var(--bg-card)', border: '1px solid var(--border-1)',
          borderRadius: 12, padding: '28px 56px 34px 36px', minHeight: 520 }}>
          {header}
          {rawOnly && mode === 'markdown' && (
            <div style={{ fontSize: 12, color: 'var(--text-4)', marginBottom: 10 }}>
              This file uses Markdown the visual editor can't keep (a table or HTML), so it opens as Markdown.
              Editing in Write view rewrites those parts.
            </div>
          )}
          {loading && <div style={{ fontSize: 13, color: 'var(--text-4)' }}>Loading…</div>}
          <div style={{ display: showEditor && !loading ? 'block' : 'none',
            background: streaming ? 'var(--accent-soft)' : undefined, borderRadius: 6, transition: 'background .2s' }}>
            <EditorContent editor={editor} />
          </div>
          {!showEditor && !loading && (
            <textarea className="mono" aria-label="Markdown source" value={value} readOnly={readOnly}
              onChange={(e) => onChange(e.target.value)} spellCheck={false}
              style={{ display: 'block', width: '100%', boxSizing: 'border-box', minHeight: 480, border: '1px solid var(--border-2)',
                borderRadius: 10, background: streaming ? 'var(--accent-soft)' : 'var(--bg-app)', color: 'var(--ink)', fontSize: 13,
                lineHeight: 1.65, padding: '16px 18px', outline: 'none', resize: 'vertical' }} />
          )}
          {showEditor && blank && footer}
        </div>
      </div>
    </>
  )
}

function Toolbar({ editor, disabled }: { editor: Editor | null; disabled: boolean }) {
  const st = useEditorState({
    editor,
    selector: ({ editor: e }) => e ? {
      h1: e.isActive('heading', { level: 1 }),
      h2: e.isActive('heading', { level: 2 }),
      bold: e.isActive('bold'),
      italic: e.isActive('italic'),
      ul: e.isActive('bulletList'),
      ol: e.isActive('orderedList'),
      link: e.isActive('link'),
      href: (e.getAttributes('link').href as string | undefined) ?? '',
    } : null,
  })
  const [linkOpen, setLinkOpen] = useState(false)
  const [url, setUrl] = useState('')
  const off = disabled || !editor

  const chain = () => editor!.chain().focus()
  const applyLink = () => {
    if (!editor) return
    const href = url.trim()
    if (!href) chain().extendMarkRange('link').unsetLink().run()
    else chain().extendMarkRange('link').setLink({ href }).run()
    setLinkOpen(false)
  }
  const btn = (label: string, on: boolean | undefined, run: () => void, child: React.ReactNode, extra?: React.CSSProperties) => (
    <button type="button" className={`dw-tb${on ? ' on' : ''}`} aria-label={label} title={label} aria-pressed={!!on}
      disabled={off} onMouseDown={(e) => e.preventDefault()} onClick={run} style={extra}>{child}</button>
  )
  const sep = <span style={{ width: 1, height: 18, background: 'var(--border-3)', margin: '0 6px' }} />

  return (
    <div style={{ padding: '8px 28px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 2,
      background: 'var(--bg-rail)', flexWrap: 'wrap' }}>
      {btn('Heading 1', st?.h1, () => chain().toggleHeading({ level: 1 }).run(), <span className="serif">H1</span>)}
      {btn('Heading 2', st?.h2, () => chain().toggleHeading({ level: 2 }).run(), <span className="serif">H2</span>)}
      {sep}
      {btn('Bold', st?.bold, () => chain().toggleBold().run(), 'B')}
      {btn('Italic', st?.italic, () => chain().toggleItalic().run(), 'I', { fontStyle: 'italic', fontFamily: "'Newsreader', serif" })}
      {sep}
      {btn('Bulleted list', st?.ul, () => chain().toggleBulletList().run(),
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01" /></svg>)}
      {btn('Numbered list', st?.ol, () => chain().toggleOrderedList().run(),
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M10 6h10M10 12h10M10 18h10M4 5h1v4M4 18h2l-2-3h2" /></svg>)}
      {btn('Link', st?.link || linkOpen, () => { setUrl(st?.href ?? ''); setLinkOpen((o) => !o) },
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" /></svg>)}
      {linkOpen && !off && (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginLeft: 6 }}>
          <input aria-label="Link URL" autoFocus value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…"
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); applyLink() } if (e.key === 'Escape') setLinkOpen(false) }}
            style={{ width: 220, border: '1px solid var(--border-3)', background: 'var(--bg-card)', borderRadius: 7, padding: '4px 8px',
              fontSize: 12.5, color: 'var(--ink)', outline: 'none', fontFamily: 'inherit' }} />
          <button type="button" className="linkbtn" onClick={applyLink}>{url.trim() ? 'Apply' : 'Remove'}</button>
        </span>
      )}
      <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-4)' }}>
        Formatting shows as you type. Switch to Markdown for the raw file.
      </span>
    </div>
  )
}

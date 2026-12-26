import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import {
  activateProfile, createBlankDraft, createProfile, fetchApplications, fetchConnections,
  fetchDrafts, fetchPostings, fetchProfile, fetchProfiles, fetchStatus, fetchWatchlist,
} from './api'
import { useAgentChat } from './chat'
import type {
  ApplicationRecord, Connection, DraftSummary, LoadState, Page, Posting, Profile, ProfileSummary,
  Status, WatchlistCompany,
} from './types'
import Sidebar from './components/Sidebar'
import ChatPage from './components/ChatPage'
import PostingsPage from './components/PostingsPage'
import ApplicationsPage from './components/ApplicationsPage'
import ProfilePage from './components/ProfilePage'
import ConnectionsPage from './components/ConnectionsPage'
import AnswerHistoryPage from './components/AnswerHistoryPage'
import DraftModal from './components/DraftModal'
import BatchReview from './components/BatchReview'
import type { CraftChoice } from './components/CraftMenu'
import ApplyModal from './components/ApplyModal'
import BugReportModal from './components/BugReportModal'
import Onboarding from './components/Onboarding'
import LaunchScreen from './components/LaunchScreen'
import { NewProfileModal, SwitchConfirmModal } from './components/ProfileModals'

// TipTap lives only on the Documents page: load it on first visit.
const DocumentsPage = lazy(() => import('./components/DocumentsPage'))

/* A profile with no name or email yet is "incomplete" — the wizard auto-opens
   on its first load (dismissible; reopens next launch until the basics exist). */
const isIncomplete = (p: Profile) =>
  !(p.facts.full_name ?? '').trim() || !(p.facts.email ?? '').trim()

const PAGES: Page[] = ['chat', 'postings', 'applications', 'documents', 'history', 'profile', 'connections']

type CraftJob = { company: string; job_title: string; url: string }

/* Navigation is state-switched; the hash is only read once at load so a
   surface can be deep-linked (e.g. localhost:8765/#profile) for QA. */
const initialPage = (): Page => {
  const h = window.location.hash.replace('#', '') as Page
  return PAGES.includes(h) ? h : 'chat'
}

export default function App() {
  const [page, setPage] = useState<Page>(initialPage)
  const [theme, setTheme] = useState<'light' | 'dark'>(
    () => (localStorage.getItem('applyer-theme') as 'light' | 'dark') ?? 'dark',
  )
  const [autonomous, setAutonomous] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [modalOpen, setModalOpen] = useState(false)
  const [onboardingOpen, setOnboardingOpen] = useState(
    // ?wizard=N opens setup at step N on load (design QA hook)
    () => new URLSearchParams(window.location.search).has('wizard'),
  )

  const [profiles, setProfiles] = useState<ProfileSummary[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [profilesLoaded, setProfilesLoaded] = useState(false)
  const [switchTarget, setSwitchTarget] = useState<ProfileSummary | null>(null)
  const [newProfileOpen, setNewProfileOpen] = useState(false)
  const [bugModalOpen, setBugModalOpen] = useState(false)
  const [toast, setToast] = useState('')
  const toastTimer = useRef<number | undefined>(undefined)
  const autoOpenedFor = useRef<Set<string>>(new Set())

  const [status, setStatus] = useState<Status | null>(null)
  const [postings, setPostings] = useState<Posting[]>([])
  const [postingsNote, setPostingsNote] = useState<string | undefined>()
  // 'loading' only until a profile's first answer; later reloads keep the list up
  const [postingsState, setPostingsState] = useState<LoadState>('loading')
  const [hiddenByCriteria, setHiddenByCriteria] = useState<number | undefined>()
  // employer (lowercased) -> refresh runs in a row its board has failed
  const [failingBoards, setFailingBoards] = useState<Record<string, number>>({})
  const [applications, setApplications] = useState<ApplicationRecord[]>([])
  const [profile, setProfile] = useState<Profile | null>(null)
  const [watchlist, setWatchlist] = useState<WatchlistCompany[]>([])
  const [connections, setConnections] = useState<Connection[]>([])
  const [connectionsNote, setConnectionsNote] = useState('')
  const [gmailAccount, setGmailAccount] = useState<string | null>(null)

  const chat = useAgentChat()
  const [drafts, setDrafts] = useState<DraftSummary[]>([])
  // ?draft=<id> opens that draft's editor on load (design QA hook, like ?wizard)
  const [openDraftId, setOpenDraftId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('draft'))
  const [batchOpen, setBatchOpen] = useState(false)
  const refreshDrafts = useCallback(() => {
    fetchDrafts().then((r) => setDrafts(r.drafts)).catch(() => {})
  }, [])
  // A draft card arrived (or a turn ended): the summaries changed server-side.
  useEffect(() => { refreshDrafts() }, [chat.draftIds, chat.typing, refreshDrafts])

  const showToast = useCallback((text: string) => {
    setToast(text)
    window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(''), 3200)
  }, [])

  // the refresh the list on screen came from; undefined until the first answer
  const shownRefresh = useRef<string | null | undefined>(undefined)

  const reload = useCallback(() => {
    fetchPostings()
      .then((r) => {
        shownRefresh.current = r.last_refresh
        setPostings(r.postings)
        setPostingsNote(r.note)
        setHiddenByCriteria(r.hidden_by_criteria)
        setFailingBoards(Object.fromEntries((r.companies_failed ?? []).map(
          (f) => [f.company.trim().toLowerCase(), f.consecutive ?? 1])))
        setPostingsState('ready')
      })
      .catch((e) => {
        setPostingsNote(String(e))
        // a failed reload keeps the list already on screen
        setPostingsState((s) => (s === 'ready' ? s : 'failed'))
      })
      // after the list, so nothing competes with it
      .finally(() => {
        fetchStatus().then(setStatus).catch(() => setStatus(null))
        fetchWatchlist().then((r) => setWatchlist(r.companies)).catch(() => {})
      })
    fetchApplications().then((r) => setApplications(r.applications)).catch(() => {})
    fetchProfile().then(setProfile).catch(() => {})
    refreshDrafts()
    fetchConnections()
      .then((r) => {
        setConnections(r.connections)
        setConnectionsNote(r.note)
        setGmailAccount(r.gmail_account)
      })
      .catch(() => {})
  }, [refreshDrafts])

  const loadProfiles = useCallback(() => fetchProfiles()
    .then((r) => {
      setProfiles(r.profiles)
      setActiveId(r.active_id)
      return r
    })
    .finally(() => setProfilesLoaded(true)), [])

  useEffect(() => { loadProfiles().catch(() => {}) }, [loadProfiles])

  // Load once the profile is known, and again when an agent turn ends: it may
  // have logged applications or added postings.
  useEffect(() => {
    if (activeId && !chat.typing) reload()
  }, [activeId, chat.typing, reload])

  // The server picks up cloud refreshes on its own; show each one when it lands.
  useEffect(() => {
    if (!activeId) return
    const check = () => {
      if (document.hidden) return
      fetchStatus().then((s) => {
        setStatus(s)
        if (shownRefresh.current !== undefined && s.last_refresh !== shownRefresh.current) reload()
      }).catch(() => {})
    }
    const timer = window.setInterval(check, 60_000)
    document.addEventListener('visibilitychange', check)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', check)
    }
  }, [activeId, reload])

  useEffect(() => {
    localStorage.setItem('applyer-theme', theme)
    document.documentElement.dataset.theme = theme
  }, [theme])

  // Wizard auto-opens on first load of an incomplete profile (once per
  // profile per app session — dismissing it sticks until the next launch).
  useEffect(() => {
    if (!profile || !activeId) return
    if (isIncomplete(profile) && !autoOpenedFor.current.has(activeId)) {
      autoOpenedFor.current.add(activeId)
      setOnboardingOpen(true)
    }
  }, [profile, activeId])

  // Another profile's list must not stay up while its own loads.
  const clearPostings = () => {
    setPostings([])
    setPostingsNote(undefined)
    setHiddenByCriteria(undefined)
    setPostingsState('loading')
  }

  const activate = async (p: ProfileSummary) => {
    try {
      const r = await activateProfile(p.id)
      if (r.active_id !== activeId) clearPostings()
      setProfiles(r.profiles)
      setActiveId(r.active_id)
      setSwitchTarget(null)
      setSelected(new Set())
      showToast(`Now applying as ${p.name}`)
    } catch (e) {
      setSwitchTarget(null)
      showToast(String((e as Error).message))
    }
  }

  const onCreateProfile = async (name: string) => {
    const r = await createProfile(name)
    clearPostings()
    setProfiles(r.profiles)
    setActiveId(r.active_id)
    setNewProfileOpen(false)
    showToast(`Now applying as ${name}`)
    // brand-new profile → straight into setup
    setOnboardingOpen(true)
  }

  const selectedPostings = postings.filter((p) => selected.has(p.url))

  /* Craft from blank (chat pen button, posting rows, job modal). A template
     needs the agent to read the posting + form; a blank letter or note is
     just a new draft opened in the editor. */
  const craft = async (choice: CraftChoice, job?: CraftJob) => {
    if (choice === 'template') {
      if (!job?.url) return
      setPage('chat')
      chat.sendWhenIdle(`/craft template ${job.url}`)
      return
    }
    try {
      const d = await createBlankDraft(choice, job ?? {})
      refreshDrafts()
      setOpenDraftId(d.id)
    } catch (e) {
      showToast(String((e as Error).message))
    }
  }

  // Drafts still waiting on the user (Jobs badge).
  const toReview = drafts.filter((d) =>
    d.status === 'draft' || (d.has_proposed && d.status !== 'superseded')).length

  const launchApply = (auto: boolean, tailorUrls: string[] = []) => {
    const urls = selectedPostings.map((p) => p.url)
    if (!urls.length) return
    setModalOpen(false)
    setSelected(new Set())
    setPage('chat')
    const batch = `/apply-batch ${auto ? 'autonomous ' : ''}${urls.join(' ')}`
    const tailor = tailorUrls.filter((u) => urls.includes(u))
    if (!tailor.length) {
      chat.send(batch)
      return
    }
    // One turn per tailored role (a single "tailor all of these" message got
    // skipped by the model), then the batch. Each tailoring produces drafts;
    // the next prompt goes out once they are all approved (see the gate in
    // ChatPage / chat.ts). apply-batch auto-picks up the approved cover
    // letter + tailored resume via get_job_artifacts.
    chat.enqueue([...tailor.map((u) => `/tailor-application ${u}`), batch])
  }

  // Launch screen renders INSTEAD of the shell until a profile is active.
  if (profilesLoaded && !activeId) {
    return (
      <div data-theme={theme} style={{ height: '100vh', background: 'var(--bg-app)', color: 'var(--ink)' }}>
        <LaunchScreen
          profiles={profiles}
          onPick={(p) => activate(p)}
          onNew={() => setNewProfileOpen(true)}
        />
        {newProfileOpen && (
          <NewProfileModal onCancel={() => setNewProfileOpen(false)} onCreate={onCreateProfile} />
        )}
      </div>
    )
  }

  return (
    <div
      data-theme={theme}
      style={{
        display: 'flex', height: '100vh', width: '100%', overflow: 'hidden',
        background: 'var(--bg-app)', color: 'var(--ink)', position: 'relative',
      }}
    >
      <Sidebar
        page={page} setPage={setPage} status={status} profile={profile}
        profiles={profiles}
        newCount={postings.filter((p) => p.is_new).length}
        toReview={toReview}
        pendingConnections={connections.filter((c) => !c.connected).length}
        theme={theme} setTheme={setTheme}
        onSwitchRequest={setSwitchTarget}
        onNewProfile={() => setNewProfileOpen(true)}
        onReportBug={() => setBugModalOpen(true)}
      />
      <main style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        {page === 'chat' && (
          <ChatPage
            chat={chat} autonomous={autonomous} setAutonomous={setAutonomous}
            watchlist={watchlist}
            refreshWatchlist={() => fetchWatchlist().then((r) => setWatchlist(r.companies))}
            drafts={drafts} openDraft={setOpenDraftId}
            onCraft={(choice) => craft(choice)}
            onOpenBatch={() => setBatchOpen(true)}
          />
        )}
        {page === 'postings' && (
          <PostingsPage
            postings={postings} state={postingsState} note={postingsNote} status={status}
            selected={selected} setSelected={setSelected}
            autonomous={autonomous} setAutonomous={setAutonomous}
            openApply={() => setModalOpen(true)}
            reload={reload}
            profileName={profile?.facts.first_name?.trim()
              || profile?.facts.full_name?.trim()?.split(/\s+/)[0]}
            hiddenByCriteria={hiddenByCriteria}
            failingBoards={failingBoards}
            openCriteria={() => setPage('profile')}
            onCraft={craft}
            onOpenDraft={setOpenDraftId}
          />
        )}
        {page === 'applications' && <ApplicationsPage applications={applications} />}
        {page === 'documents' && (
          <Suspense fallback={<div style={{ padding: 34, fontSize: 13, color: 'var(--text-4)' }}>Loading documents…</div>}>
            <DocumentsPage chatBusy={chat.typing}
              onRegenerateResume={() => chat.sendWhenIdle('/regenerate-resume')} />
          </Suspense>
        )}
        {page === 'history' && <AnswerHistoryPage />}
        {page === 'profile' && (
          <ProfilePage profile={profile} openOnboarding={() => setOnboardingOpen(true)} />
        )}
        {page === 'connections' && (
          <ConnectionsPage connections={connections} note={connectionsNote} />
        )}
      </main>
      {batchOpen && (
        <BatchReview
          drafts={drafts.filter((d) => chat.draftIds.includes(d.id))}
          agentAware={() => false}
          openDraft={setOpenDraftId}
          sendToAgent={(t) => { chat.sendWhenIdle(t); setBatchOpen(false) }}
          onChanged={refreshDrafts}
          onClose={() => setBatchOpen(false)}
        />
      )}
      {openDraftId && (
        <DraftModal
          key={openDraftId}
          draftId={openDraftId}
          onClose={() => { setOpenDraftId(null); refreshDrafts() }}
          profileName={profile?.facts.full_name ?? ''}
          agentAware={chat.draftIds.includes(openDraftId) && !batchOpen}
          chatConnected={chat.connected}
          sendToAgent={chat.sendWhenIdle}
          onChanged={refreshDrafts}
          onOpenDraft={setOpenDraftId}
        />
      )}
      {modalOpen && (
        <ApplyModal
          jobs={selectedPostings} autonomous={autonomous}
          onClose={() => setModalOpen(false)}
          onConfirm={(tailorUrls) => launchApply(autonomous, tailorUrls)}
        />
      )}
      {onboardingOpen && profile && (
        <Onboarding
          profile={profile} connections={connections} gmailAccount={gmailAccount}
          onClose={() => { setOnboardingOpen(false); reload(); loadProfiles().catch(() => {}) }}
          onProfileSaved={setProfile}
          goToJobs={() => setPage('chat')}
        />
      )}
      {switchTarget && (
        <SwitchConfirmModal
          target={switchTarget}
          onCancel={() => setSwitchTarget(null)}
          onConfirm={() => activate(switchTarget)}
        />
      )}
      {newProfileOpen && (
        <NewProfileModal onCancel={() => setNewProfileOpen(false)} onCreate={onCreateProfile} />
      )}
      {bugModalOpen && (
        <BugReportModal
          page={page}
          onCancel={() => setBugModalOpen(false)}
          onSent={() => { setBugModalOpen(false); showToast('Thanks — bug logged for the next improvement run') }}
        />
      )}
      {toast && (
        <div style={{
          position: 'absolute', left: '50%', bottom: 26, transform: 'translateX(-50%)',
          background: '#2B2723', color: '#F6F1E8', padding: '11px 20px',
          borderRadius: 14, fontSize: 13.5, fontWeight: 500, zIndex: 90,
          boxShadow: '0 10px 30px rgba(43,39,35,0.28)', animation: 'fadeUp .25s ease',
        }}>
          {toast}
        </div>
      )}
    </div>
  )
}

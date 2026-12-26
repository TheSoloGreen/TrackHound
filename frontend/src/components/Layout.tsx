import { Link, NavLink, useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { LayoutDashboard, Library, FileVideo, Settings, LogOut, ListChecks, Moon, Sun, UserRound } from 'lucide-react'
import { useAuth } from '../hooks/useAuth'
import { useScanStatus } from '../hooks/useScanStatus'
import { usePageMemory } from '../hooks/usePageMemory'
import { useJobs } from '../hooks/useJobs'
import BuildVersion from './BuildVersion'

const navItems = [
  { to: '/', icon: LayoutDashboard, label: 'Overview' },
  { to: '/library', icon: Library, label: 'Library' },
  { to: '/files', icon: FileVideo, label: 'Files' },
  { to: '/jobs', icon: ListChecks, label: 'Jobs' },
  { to: '/settings', icon: Settings, label: 'Settings' },
]

export default function Layout({ children }: { children: React.ReactNode }) {
  useScanStatus()
  const { data } = useJobs()
  const { user, logout, authRequired } = useAuth()
  const missingOrigin = usePageMemory(user?.id)
  const navigate = useNavigate()
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const themeLabel = dark ? 'Switch to light mode' : 'Switch to dark mode'
  const active = data?.items.some(job => ['running', 'queued'].includes(job.status))
  return <div className="min-h-screen app-frame">
    <a href="#content" className="sr-only focus:not-sr-only">Skip to content</a>
    <header className="app-header">
      <div className="shell flex items-center justify-between gap-3 h-16 md:h-[72px]">
        <Link to="/" className="flex items-center gap-2.5 text-xl font-bold tracking-tight">
          <img src="/trackhound.png" width="34" height="34" alt="" />TrackHound
        </Link>
        <nav aria-label="Main" className="main-nav">
          {navItems.map(({to, label, icon: Icon}) =>
            <NavLink key={to} to={to}>
              <Icon size={18} />{label}
              {to === '/jobs' && active && <span className="size-2 rounded-full bg-orange-500 absolute right-1 top-1" aria-label="Jobs active" />}
            </NavLink>)}
        </nav>
        <div className="flex items-center gap-1">
          <button className="icon-btn" title={themeLabel} aria-label={themeLabel} onClick={() => {
            document.documentElement.classList.toggle('dark', !dark)
            localStorage.setItem('trackhound-theme', dark ? 'light' : 'dark')
            setDark(!dark)
          }}>{dark ? <Sun size={19} /> : <Moon size={19} />}</button>
          <Link to="/account" aria-label="Account" title="Account" className="icon-btn">
            {user?.plex_thumb_url ? <img className="size-7 rounded-full" src={user.plex_thumb_url} alt="" /> : <UserRound size={19} />}
            <span className="hidden lg:block max-w-28 truncate">{user?.username || user?.plex_username}</span>
          </Link>
          {authRequired && <button className="icon-btn" onClick={async () => { await logout(); navigate('/login') }}
            title="Logout" aria-label="Logout"><LogOut size={18} /></button>}
        </div>
      </div>
    </header>
    <main id="content" tabIndex={-1} className="shell py-6 md:py-9">
      {missingOrigin && <p role="status" className="panel p-3 mb-4 text-sm">The previous row is no longer in these results. Your filters are still in place.</p>}
      {children}
    </main>
    <footer className="shell pb-5 text-xs text-gray-500"><BuildVersion /></footer>
  </div>
}

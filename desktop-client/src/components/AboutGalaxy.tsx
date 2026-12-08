import { Download, LoaderCircle, Moon, RefreshCw, Sun } from 'lucide-react'
import ReleaseNotes from './ReleaseNotes'
import './updates.css'

type Props = { status: UpdateStatus | null; theme: ThemeMode; onThemeChange: (theme: ThemeMode) => void; onCheck: () => void; onInstall: () => void }
export default function AboutGalaxy({ status, theme, onThemeChange, onCheck, onInstall }: Props) {
  const busy = status && ['checking', 'downloading', 'verifying', 'installing'].includes(status.phase)
  const available = status?.release && status.phase === 'available'
  const showNotes = status?.release && (available || (status.phase === 'current' && status.release.version === status.current_version))
  return <section className="console-panel" aria-label="关于挚 AI">
    <div className="console-scroll"><div className="console-body about-galaxy">
      <div className="about-banner"><img src="./brand/brand-banner.png" alt="挚 AI · 让每一家门店，都拥有智能经营伙伴" /></div>
      <div className="about-identity"><span className="about-symbol"><img src="./brand/app-icon.png" alt="" /></span>
        <div><h1>挚 AI（ZHI AI）</h1><span className="about-version">版本 {status?.current_version || '读取中'} · 连锁企业 AI 经营操作系统</span></div>
      </div>
      <p className="about-description">挚 AI 是为连锁企业打造的智能经营伙伴工作台。通过自然对话连接有赞、聚水潭、飞书与管家婆等业务平台，帮助团队成员查询门店数据、洞察经营情况、处理日常任务，并生成可下载的业务报告。每位成员使用独立授权，共享企业能力配置，让协作更高效。</p>
      <div className="about-credits"><div><span>CEO</span><strong>陈宇卓</strong></div><div><span>Developer</span><strong>chiaki</strong></div></div>
      <section className="about-update" aria-labelledby="appearance-heading">
        <div><h3 id="appearance-heading">外观主题</h3><p>切换工作台与登录页的浅色或深色模式，客户端会自动记住您的选择。</p></div>
        <div className="theme-segmented" role="group" aria-label="外观主题选择">
          <button type="button" className={theme === 'light' ? 'active' : ''} aria-pressed={theme === 'light'} onClick={() => onThemeChange('light')}>
            <Sun size={14} aria-hidden="true" />
            <span>浅色</span>
          </button>
          <button type="button" className={theme === 'dark' ? 'active' : ''} aria-pressed={theme === 'dark'} onClick={() => onThemeChange('dark')}>
            <Moon size={14} aria-hidden="true" />
            <span>深色</span>
          </button>
        </div>
      </section>
      <section className="about-update" aria-labelledby="update-heading">
        <div><h3 id="update-heading">软件更新</h3><p role="status">{status?.phase === 'checking' ? '正在检查新版本…' : status?.phase === 'current' ? '当前已是最新版本。' : status?.phase === 'available' ? `新版本 ${status.release?.version} 已发布。` : status?.phase === 'error' ? status.message : status?.phase === 'downloading' ? `正在下载 ${status.percent}%` : status?.phase === 'verifying' ? '正在校验安装包…' : status?.phase === 'installing' ? '正在安装，即将重新打开。' : '启动时自动检查，也可手动检查更新。'}</p></div>
        <button type="button" className="console-ghost" disabled={!!busy} onClick={onCheck}>{status?.phase === 'checking' ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}检查更新</button>
      </section>
      {showNotes && <div className="about-release"><h3>{available ? '新版本' : '本版本更新内容'} {status.release!.version}</h3><ReleaseNotes notes={status.release!.notes} />{available && <button type="button" className="console-primary" onClick={onInstall}><Download size={15} />下载并安装</button>}</div>}
      <p className="about-footer">连接业务 · 洞察经营 · 智能执行 · 持续增长</p>
    </div></div>
  </section>
}

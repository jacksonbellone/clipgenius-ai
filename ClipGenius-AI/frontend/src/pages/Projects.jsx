import { useEffect, useState } from 'react'
import { Upload, Search } from 'lucide-react'
import { api } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { ProjectCard } from './Dashboard.jsx'

export default function ProjectsPage() {
  const { onJobDone } = useApp()
  const [projects, setProjects] = useState(null)
  const [q, setQ] = useState('')
  const load = () => api.get('/api/projects').then(setProjects).catch(() => setProjects([]))
  useEffect(() => { load(); return onJobDone(load) }, [onJobDone])
  useEffect(() => { const iv = setInterval(load, 3000); return () => clearInterval(iv) }, [])
  const shown = (projects || []).filter((p) => p.name.toLowerCase().includes(q.toLowerCase()))
  return (
    <div className="page">
      <div className="page-head">
        <div><h1>Projects</h1><p>Every video you import is saved as a project automatically.</p></div>
        <div className="row">
          <div style={{ position: 'relative' }}>
            <Search size={15} style={{ position: 'absolute', left: 10, top: 10.5, color: '#6b6b80' }} />
            <input className="input" style={{ paddingLeft: 32, width: 240 }} placeholder="Search projects" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <button className="btn primary" onClick={() => navigate('/new')}><Upload size={16} /> New video</button>
        </div>
      </div>
      {projects && shown.length === 0 && <div className="card empty">{projects.length ? 'No matching projects.' : 'No projects yet. Upload a video to get started.'}</div>}
      <div className="grid cards">{shown.map((p) => <ProjectCard key={p.id} p={p} />)}</div>
    </div>
  )
}

import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'

class ErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { error: null } }
  static getDerivedStateFromError(error) { return { error } }
  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 40, maxWidth: 640 }}>
          <h2>Something went wrong in the interface</h2>
          <p className="muted">Your projects and videos are safe. Reload the page to continue.</p>
          <pre className="log mono">{String(this.state.error?.stack || this.state.error)}</pre>
          <button className="btn primary" onClick={() => window.location.reload()}>Reload</button>
        </div>
      )
    }
    return this.props.children
  }
}

createRoot(document.getElementById('root')).render(
  <ErrorBoundary><App /></ErrorBoundary>,
)

type NavLink = { label: string; href: string }
type NavAction = {
  label: string
  onClick: () => void
  tone?: 'accent' | 'danger' | 'quiet'
  disabled?: boolean
}

type OperationsNavProps = {
  area: string
  links: NavLink[]
  connection?: { label: string; state: string }
  actions: NavAction[]
}

export default function OperationsNav({ area, links, connection, actions }: OperationsNavProps) {
  return <nav className="operations-nav" aria-label="Primary navigation">
    <div className="operations-nav-inner">
      <a className="operations-brand" href="#page-top" aria-label="Ops Copilot home">
        <span className="operations-brand-mark" aria-hidden="true">OC</span>
        <span className="operations-brand-copy"><strong>Ops Copilot</strong><small>{area} Workspace</small></span>
      </a>

      <div className="operations-links">
        {links.map(link => <a className="operations-link" href={link.href} key={link.href}>{link.label}</a>)}
      </div>

      <div className="operations-controls">
        {connection && <span className="operations-connection" data-state={connection.state.toLowerCase()}>
          <i aria-hidden="true" />{connection.label}
        </span>}
        <div className="operations-actions">
          {actions.map(action => <button
            className={`operations-action ${action.tone || 'quiet'}`}
            disabled={action.disabled}
            key={action.label}
            onClick={action.onClick}
            type="button"
          >{action.label}</button>)}
        </div>
      </div>
    </div>
  </nav>
}

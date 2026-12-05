import { Children, isValidElement, useEffect, useId, useRef, useState, type ChangeEvent, type KeyboardEvent, type ReactNode } from 'react'

type OptionProps = { value?: string; disabled?: boolean; children?: ReactNode }
type Props = {
  value: string
  onChange: (event: ChangeEvent<HTMLSelectElement>) => void
  children: ReactNode
  'aria-label'?: string
  className?: string
  disabled?: boolean
  required?: boolean
}

export default function SelectMenu({ value, onChange, children, className = '', disabled = false, required = false, ...ariaProps }: Props) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuId = useId()
  const options = Children.toArray(children).filter(isValidElement).map(option => {
    const props = option.props as OptionProps
    return { value: String(props.value ?? ''), label: props.children, disabled: Boolean(props.disabled) }
  })
  const selected = options.find(option => option.value === value) ?? options[0]
  const enabledOptions = options.filter(option => !option.disabled)

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [open])

  function choose(nextValue: string) {
    onChange({ target: { value: nextValue } } as ChangeEvent<HTMLSelectElement>)
    setOpen(false)
    triggerRef.current?.focus()
  }

  function focusOption(index: number) {
    const optionsElement = rootRef.current?.querySelectorAll<HTMLButtonElement>('[role="option"]:not(:disabled)')
    optionsElement?.[Math.max(0, Math.min(index, (optionsElement.length || 1) - 1))]?.focus()
  }

  function handleTriggerKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      window.setTimeout(() => focusOption(Math.max(0, enabledOptions.findIndex(option => option.value === value))), 0)
    } else if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault()
      setOpen(current => !current)
    }
  }

  function handleOptionKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const focused = enabledOptions.findIndex(option => option.value === (document.activeElement as HTMLButtonElement)?.dataset.value)
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? enabledOptions.length - 1 : focused + (event.key === 'ArrowDown' ? 1 : -1)
      focusOption((next + enabledOptions.length) % enabledOptions.length)
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      const activeValue = (document.activeElement as HTMLButtonElement)?.dataset.value
      if (activeValue !== undefined) choose(activeValue)
    } else if (event.key === 'Escape') {
      setOpen(false)
      triggerRef.current?.focus()
    } else if (event.key === 'Tab') {
      setOpen(false)
    }
  }

  return <div className={`select-menu ${className}`} ref={rootRef}>
    <button ref={triggerRef} className="select-menu-trigger" type="button" disabled={disabled} aria-label={ariaProps['aria-label']} aria-haspopup="listbox" aria-expanded={open} aria-controls={menuId} aria-required={required} onClick={() => setOpen(current => !current)} onKeyDown={handleTriggerKeyDown}>
      <span>{selected?.label ?? ''}</span><span className="select-menu-chevron" aria-hidden="true" />
    </button>
    {open && <div className="select-menu-options" id={menuId} role="listbox" aria-label={ariaProps['aria-label']} onKeyDown={handleOptionKeyDown}>
      {options.map((option, index) => <button key={`${option.value}-${index}`} type="button" role="option" aria-selected={option.value === value} disabled={option.disabled} data-value={option.value} className="select-menu-option" tabIndex={-1} onClick={() => choose(option.value)}>{option.label}</button>)}
    </div>}
  </div>
}

import { Component } from 'react'
import { Button } from '@/components/ui/button'

export class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidUpdate(prevProps) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null })
    }
  }

  componentDidCatch(error, info) {
    console.error('页面渲染出错', error, info)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="flex flex-col items-center justify-center gap-3 rounded-xl border bg-card p-6 py-16 text-center">
        <div className="text-[14px] font-medium">页面渲染出错</div>
        <div className="mono max-w-[720px] break-all text-[11px] text-muted-foreground">{String(this.state.error?.message || this.state.error)}</div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => this.setState({ error: null })}>
            重试
          </Button>
          <Button size="sm" onClick={() => window.location.reload()}>
            重新加载
          </Button>
        </div>
      </div>
    )
  }
}

import { Component } from 'react'
import { Button } from '@/components/ui/button'

function isChunkLoadError(error) {
  const msg = String(error?.message || error || '')
  return error?.name === 'ChunkLoadError' || /dynamically imported module|importing a module script failed|loading chunk .* failed|chunkloaderror/i.test(msg)
}

export class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidUpdate(prevProps) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      // React.lazy 会缓存失败的 thenable，路由切换重渲染也只会拿到同一个
      // rejection；分块加载失败必须重新拉取入口，不能只清 error state。
      if (isChunkLoadError(this.state.error)) return
      this.setState({ error: null })
    }
  }

  componentDidCatch(error, info) {
    console.error('页面渲染出错', error, info)
  }

  retry = () => {
    if (isChunkLoadError(this.state.error)) {
      window.location.reload()
      return
    }
    this.setState({ error: null })
  }

  render() {
    if (!this.state.error) return this.props.children
    const chunkError = isChunkLoadError(this.state.error)
    return (
      <div className="flex flex-col items-center justify-center gap-3 rounded-xl border bg-card p-6 py-16 text-center">
        <div className="text-[14px] font-medium">页面渲染出错</div>
        <div className="mono max-w-[720px] break-all text-[11px] text-muted-foreground">
          {chunkError ? '页面资源已更新，需要重新加载' : String(this.state.error?.message || this.state.error)}
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={this.retry}>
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

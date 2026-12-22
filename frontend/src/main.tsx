import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';

type AppErrorBoundaryState = { error: Error | null };

/**
 * 顶层异常捕获边界，避免移动端 WebView 白屏无提示
 */
class AppErrorBoundary extends React.Component<React.PropsWithChildren, AppErrorBoundaryState> {
  state: AppErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): AppErrorBoundaryState {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <main className="app-fallback">
          <h1>AI Q版拼豆图纸生成器</h1>
          <p>页面渲染遇到了一点问题，请点击下方按钮重新加载。</p>
          <pre>{this.state.error.message}</pre>
          <button type="button" onClick={() => window.location.reload()}>
            重新加载
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <AppErrorBoundary>
      <App />
    </AppErrorBoundary>
  </React.StrictMode>,
);

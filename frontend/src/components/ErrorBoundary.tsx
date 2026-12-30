import React from 'react';
import { AlertTriangle } from 'lucide-react';

interface Props {
  children: React.ReactNode;
  fallbackTitle?: string;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || 'Render error' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          className="card-elevated"
          style={{
            padding: 20,
            display: 'flex',
            alignItems: 'center',
            gap: 12,
            color: 'var(--text-secondary)',
          }}
        >
          <AlertTriangle size={20} color="#f59e0b" />
          <div>
            <div style={{ fontWeight: 600, color: 'var(--text-primary)' }}>
              {this.props.fallbackTitle ?? 'Visualization unavailable'}
            </div>
            <div className="mono" style={{ fontSize: 11, marginTop: 2 }}>
              {this.state.message}
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

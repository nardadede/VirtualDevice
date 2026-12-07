const loginEmailKey = (workspace: string) => `virtualdevice:login-email:${workspace.replace(/\/$/, '')}`;

export function rememberLoginEmail(workspace: string, email: string) {
  try {
    window.sessionStorage.setItem(loginEmailKey(workspace), email);
  } catch {
    // The browser may block storage. Manual sign-in is still available.
  }
}

export function readLoginEmail(workspace: string) {
  if (!workspace) return '';
  try {
    return window.sessionStorage.getItem(loginEmailKey(workspace)) ?? '';
  } catch {
    return '';
  }
}

export function clearLoginEmail(workspace: string) {
  if (!workspace) return;
  try {
    window.sessionStorage.removeItem(loginEmailKey(workspace));
  } catch {
    // No stored value is accessible to remove.
  }
}

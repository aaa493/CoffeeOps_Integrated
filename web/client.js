async function workspaceRequest(workspace, path, payload) {
  const options = payload ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)} : {};
  const response = await fetch('/api/' + workspace + '/' + path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || '请求失败，请重试。');
  return body;
}

function api(path, payload) {
  return workspaceRequest(location.pathname.split('/')[1], path, payload);
}

const form = document.querySelector('#inviteForm');
const emailInput = document.querySelector('#emails');
const emailCount = document.querySelector('#emailCount');
const sendButton = document.querySelector('#sendButton');
const clearButton = document.querySelector('#clearButton');
const loadAccountsButton = document.querySelector('#loadAccountsButton');
const manualModeButton = document.querySelector('#manualModeButton');
const manualTokenPanel = document.querySelector('#manualTokenPanel');
const accountSelect = document.querySelector('#accountSelect');
const resultBox = document.querySelector('#result');
const statusText = document.querySelector('#statusText');
const linksBox = document.querySelector('#links');

let accounts = [];

function splitEmails(raw) {
  return (raw || '').split(/[,;\s]+/).map((item) => item.trim()).filter(Boolean);
}

function updateEmailCount() {
  const unique = new Set(splitEmails(emailInput.value).map((email) => email.toLowerCase()));
  emailCount.textContent = `${unique.size} 个邮箱`;
}

function setStatus(text, isError = false) {
  statusText.textContent = text;
  statusText.classList.toggle('error', isError);
}

function setResult(data, isError = false) {
  resultBox.textContent = JSON.stringify(data, null, 2);
  setStatus(isError ? '请求失败' : '请求完成', isError);
}

async function readResponse(response) {
  const text = await response.text();
  if (!text.trim()) {
    return {
      __parseError: true,
      error: '后端返回了空响应',
      status: response.status,
      statusText: response.statusText,
      raw: text,
    };
  }

  try {
    return JSON.parse(text);
  } catch (error) {
    return {
      __parseError: true,
      error: '后端返回的不是有效 JSON',
      detail: error.message || String(error),
      status: response.status,
      statusText: response.statusText,
      raw: text,
    };
  }
}

async function postJSON(url, payload) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await readResponse(response);
  if (!response.ok || data.__parseError) {
    const message = data.error || `HTTP ${response.status}`;
    const error = new Error(message);
    error.payload = data;
    throw error;
  }
  return data;
}

function cpaPayload() {
  return {
    cpa_origin: document.querySelector('#cpaOrigin').value.trim(),
    management_key: document.querySelector('#managementKey').value.trim(),
  };
}

function selectedAccount() {
  return accounts.find((account) => account.name === accountSelect.value) || null;
}

function renderAccounts(nextAccounts) {
  accounts = Array.isArray(nextAccounts) ? nextAccounts : [];
  accountSelect.innerHTML = '';
  if (!accounts.length) {
    accountSelect.appendChild(new Option('未找到 Codex 账号', ''));
    return;
  }
  for (const account of accounts) {
    const label = [account.email, account.account, account.name].filter(Boolean).join(' - ') || account.name;
    const option = new Option(label, account.name);
    option.dataset.authIndex = account.auth_index || '';
    accountSelect.appendChild(option);
  }
}

async function loadAccounts() {
  loadAccountsButton.disabled = true;
  setStatus('正在加载 CPA 账号');
  try {
    const data = await postJSON('/api/cpa/accounts', cpaPayload());
    renderAccounts(data.accounts);
    setResult({ accounts: data.accounts }, false);
    if (accounts.length) {
      await fillSelectedAccountDetails();
    }
  } catch (error) {
    setResult(error.payload || { error: error.message || String(error) }, true);
  } finally {
    loadAccountsButton.disabled = false;
  }
}

async function fillSelectedAccountDetails() {
  const account = selectedAccount();
  if (!account) return;
  if (account.chatgpt_account_id) {
    document.querySelector('#accountId').value = account.chatgpt_account_id;
  }
  if (account.proxy_url) {
    document.querySelector('#proxyUrl').value = account.proxy_url;
  }

  try {
    const data = await postJSON('/api/cpa/credential', {
      ...cpaPayload(),
      auth_name: account.name,
      auth_index: account.auth_index || '',
    });
    if (data.account_id) {
      document.querySelector('#accountId').value = data.account_id;
    }
    if (data.proxy_url) {
      document.querySelector('#proxyUrl').value = data.proxy_url;
    }
    setStatus(data.proxy_url ? '账号已加载，代理已自动填写' : '账号已加载');
  } catch (error) {
    setResult(error.payload || { error: error.message || String(error) }, true);
  }
}

function readPayload() {
  const account = selectedAccount();
  return {
    ...cpaPayload(),
    auth_name: account ? account.name : accountSelect.value,
    auth_index: account ? account.auth_index || '' : '',
    access_token: document.querySelector('#accessToken').value.trim(),
    account_id: document.querySelector('#accountId').value.trim(),
    cookie: document.querySelector('#cookie').value.trim(),
    emails_text: emailInput.value,
    referral_key: document.querySelector('#referralKey').value.trim(),
    base_url: document.querySelector('#baseUrl').value.trim(),
    proxy_url: document.querySelector('#proxyUrl').value.trim(),
    language: document.querySelector('#language').value.trim(),
    originator: document.querySelector('#originator').value.trim(),
    user_agent: document.querySelector('#userAgent').value.trim(),
    max_emails: Number(document.querySelector('#maxEmails').value || 10),
  };
}

function renderLinks(invites) {
  linksBox.innerHTML = '';
  for (const invite of invites || []) {
    if (!invite.invite_url) continue;
    const link = document.createElement('a');
    link.href = invite.invite_url;
    link.target = '_blank';
    link.rel = 'noreferrer';
    link.textContent = `${invite.email || 'invite'}: ${invite.invite_url}`;
    linksBox.appendChild(link);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  sendButton.disabled = true;
  linksBox.innerHTML = '';
  setStatus('正在发送');

  try {
    const response = await fetch('/api/invite', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(readPayload()),
    });
    const data = await readResponse(response);
    renderLinks(data.invites);
    setResult(data, !response.ok || data.ok === false || data.__parseError);
  } catch (error) {
    setResult({ error: error.message || String(error) }, true);
  } finally {
    sendButton.disabled = false;
  }
});

clearButton.addEventListener('click', () => {
  linksBox.innerHTML = '';
  resultBox.textContent = '{}';
  setStatus('等待发送');
});

manualModeButton.addEventListener('click', () => {
  manualTokenPanel.hidden = !manualTokenPanel.hidden;
  manualModeButton.textContent = manualTokenPanel.hidden ? '手动 Token' : '隐藏 Token';
});

loadAccountsButton.addEventListener('click', loadAccounts);
accountSelect.addEventListener('change', fillSelectedAccountDetails);
emailInput.addEventListener('input', updateEmailCount);
updateEmailCount();

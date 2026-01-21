const API_URL = "http://localhost:9000";
const WS_URL = "ws://localhost:9000/ws";

// State
let allVoices = {};
let clientId = "client_" + Math.random().toString(36).substring(7);
let ws = null;
let activeFolder = null; // Track which folder is rendering
let startTime = null;
let timerInterval = null;
let renderQueue = [];
let isBatchRunning = false;
let batchStartTime = null;
let batchTimerInterval = null;
let currentFolders = [];
let sortState = {
    column: 'name',
    ascending: true
};

// DOM Elements
const pathInput = document.getElementById('folder-path');
const browseBtn = document.getElementById('browse-btn');
const projectsList = document.getElementById('projects-list');
const projectCount = document.getElementById('project-count');
const regionSelect = document.getElementById('voice-region');
const modelSelect = document.getElementById('voice-model');
const apiStatus = document.getElementById('api-status');

// Init
document.addEventListener('DOMContentLoaded', async () => {
    checkHealth();
    connectWebSocket();
    loadVoices();

    // Image mode toggle handler
    const imageMode = document.getElementById('image-mode');
    const imageDurationGroup = document.getElementById('image-duration-group');

    imageMode.addEventListener('change', () => {
        if (imageMode.value === 'full') {
            imageDurationGroup.classList.add('hidden-field');
        } else {
            imageDurationGroup.classList.remove('hidden-field');
        }
    });

    // Disclaimer toggle handler
    const disclaimerToggle = document.getElementById('disclaimer-toggle');
    const disclaimerSettings = document.getElementById('disclaimer-settings');

    disclaimerToggle.addEventListener('change', () => {
        if (disclaimerToggle.checked) {
            disclaimerSettings.classList.remove('hidden-field');
        } else {
            disclaimerSettings.classList.add('hidden-field');
        }
    });

    // Initial states
    if (imageMode.value === 'full') imageDurationGroup.classList.add('hidden-field');
    if (!disclaimerToggle.checked) disclaimerSettings.classList.add('hidden-field');

    // Select All toggle
    document.getElementById('select-all-projects').addEventListener('change', (e) => {
        const checked = e.target.checked;
        const checkboxes = document.querySelectorAll('.project-checkbox');
        checkboxes.forEach(cb => {
            if (!cb.disabled) cb.checked = checked;
        });
    });
});

function connectWebSocket() {
    ws = new WebSocket(`${WS_URL}/${clientId}`);
    ws.onopen = () => {
        console.log("WS Connected");
    };
    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.status) {
            updateRowProgress(data.status, data.percent);
        }
    };
    ws.onclose = () => {
        setTimeout(connectWebSocket, 3000); // Reconnect
    };
}

function formatTime(ms) {
    const seconds = Math.floor(ms / 1000);
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return `${m}:${s.toString().padStart(2, '0')}`;
}

function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;

    let icon = 'fa-info-circle';
    if (type === 'success') icon = 'fa-check-circle';
    if (type === 'error') icon = 'fa-exclamation-circle';
    if (type === 'warning') icon = 'fa-exclamation-triangle';

    toast.innerHTML = `
        <i class="fa-solid ${icon}"></i>
        <span>${message}</span>
    `;

    container.appendChild(toast);

    // Auto remove after 5s
    setTimeout(() => {
        toast.style.animation = 'toast-out 0.3s ease-in forwards';
        setTimeout(() => toast.remove(), 300);
    }, 5000);
}

function updateRowProgress(message, percent) {
    if (!activeFolder) return;

    // Calculate elapsed
    let elapsed = "0:00";
    if (startTime) {
        elapsed = formatTime(Date.now() - startTime);
    }

    // Find row
    const rows = document.querySelectorAll('#projects-list tr');
    let targetRow = null;

    rows.forEach(r => {
        if (r.dataset.path === activeFolder) targetRow = r;
    });

    if (targetRow) {
        const statusCell = targetRow.querySelector('.status-cell');

        // Check termination
        const isEnded = percent >= 100 || message.includes("Stopped") || message.includes("Error") || message.includes("Cancelled");
        if (isEnded && timerInterval) {
            clearInterval(timerInterval);
            timerInterval = null;
        }

        // Update Status to Progress Bar
        if (percent < 100 && !isEnded) {
            statusCell.innerHTML = `
                <div class="inline-progress">
                    <div class="inline-progress-header" style="display:flex; justify-content:space-between; margin-bottom:4px;">
                        <span class="inline-progress-text">${percent}% - ${message}</span>
                        <span class="inline-timer" style="font-size:0.8rem; color:var(--text-muted); font-family:monospace;">${elapsed}</span>
                    </div>
                    <div class="inline-bar-bg">
                        <div class="inline-bar-fill" style="width: ${percent}%"></div>
                    </div>
                </div>
            `;
        } else if (percent >= 100) {
            // Reset to Complete
            statusCell.innerHTML = `<span class="status-ready">Complete (${elapsed})</span>`;

            // Reset Button
            resetRowUI(targetRow);
            activeFolder = null;

            if (isBatchRunning) {
                setTimeout(processQueue, 1000); // Small delay before next
            }
        } else if (isEnded) {
            statusCell.innerHTML = `<span class="status-missing">${message}</span>`;
            resetRowUI(targetRow);
            activeFolder = null;

            if (isBatchRunning) {
                setTimeout(processQueue, 1000); // Small delay before next
            }
        }
    }
}

function resetRowUI(row) {
    const btn = row.querySelector('.action-btn');
    btn.innerHTML = `<i class="fa-solid fa-clapperboard"></i> Create`;
    btn.classList.remove('stop-btn');
    btn.classList.add('render-btn');
    btn.onclick = () => window.triggerRender(encodeURIComponent(row.dataset.path));
}

// Helpers
async function checkHealth() {
    try {
        const res = await fetch(`${API_URL}/health`);
        if (res.ok) {
            apiStatus.textContent = "System Ready";
            apiStatus.style.color = "var(--success)";
        }
    } catch (e) {
        apiStatus.textContent = "Backend Offline";
        apiStatus.style.color = "var(--error)";
    }
}

async function loadVoices() {
    try {
        const res = await fetch(`${API_URL}/api/voices`);
        allVoices = await res.json();

        regionSelect.innerHTML = '<option value="">Select Region</option>';
        Object.keys(allVoices).sort().forEach(region => {
            const opt = document.createElement('option');
            opt.value = region;
            opt.textContent = region;
            regionSelect.appendChild(opt);
        });

        // Default to US English
        const defaults = ["US (en)", "United States (en)"];
        for (const d of defaults) {
            if (allVoices[d]) {
                regionSelect.value = d;
                regionSelect.dispatchEvent(new Event('change'));
                break;
            }
        }
    } catch (e) {
        console.error("Failed to load voices", e);
    }
}

// Event Listeners
regionSelect.addEventListener('change', (e) => {
    const region = e.target.value;
    modelSelect.innerHTML = '';

    if (region && allVoices[region]) {
        allVoices[region].forEach(voice => {
            const opt = document.createElement('option');
            opt.value = voice.name;
            opt.textContent = voice.friendly_name;
            modelSelect.appendChild(opt);
        });
        if (modelSelect.options.length > 0) modelSelect.selectedIndex = 0;
    } else {
        modelSelect.innerHTML = '<option value="">Select Region First</option>';
    }
});

document.getElementById('create-all-btn').addEventListener('click', async () => {
    if (isBatchRunning) {
        if (confirm("Stop batch rendering?")) {
            stopBatch();
            triggerStop();
        }
        return;
    }

    const readyProjects = [];
    const rows = document.querySelectorAll('#projects-list tr');
    rows.forEach(row => {
        const checkbox = row.querySelector('.project-checkbox');
        const statusEl = row.querySelector('.status-ready');
        if (checkbox && checkbox.checked && statusEl && !row.querySelector('.empty-state')) {
            readyProjects.push(row.dataset.path);
        }
    });

    if (readyProjects.length === 0) {
        return showToast("No ready projects to render.", "warning");
    }

    if (!confirm(`Start batch rendering for ${readyProjects.length} projects?`)) return;

    renderQueue = readyProjects;
    isBatchRunning = true;
    batchStartTime = Date.now();

    // UI Update
    document.getElementById('batch-timer').classList.remove('hidden-field');
    const totalElapsedEl = document.getElementById('total-elapsed');
    batchTimerInterval = setInterval(() => {
        totalElapsedEl.textContent = formatTime(Date.now() - batchStartTime);
    }, 1000);

    document.getElementById('create-all-btn').innerHTML = '<i class="fa-solid fa-stop"></i> Stop Batch';
    document.getElementById('create-all-btn').classList.add('stop-btn');

    processQueue();
});

function stopBatch() {
    isBatchRunning = false;
    renderQueue = [];
    if (batchTimerInterval) {
        clearInterval(batchTimerInterval);
        batchTimerInterval = null;
    }
    document.getElementById('batch-timer').classList.add('hidden-field');
    document.getElementById('create-all-btn').innerHTML = '<i class="fa-solid fa-list-check"></i> Create All';
    document.getElementById('create-all-btn').classList.remove('stop-btn');
}

async function processQueue() {
    if (!isBatchRunning || renderQueue.length === 0) {
        const finalTime = document.getElementById('total-elapsed').textContent;
        const count = renderQueue.length === 0 && isBatchRunning ? "all" : "some";

        if (renderQueue.length === 0 && isBatchRunning) {
            showToast(`Batch rendering complete! Total time: ${finalTime}`, "success");
        }

        stopBatch();
        return;
    }

    const nextPath = renderQueue.shift();

    // Update UI for queued items
    renderQueue.forEach(path => {
        const rows = document.querySelectorAll('#projects-list tr');
        rows.forEach(r => {
            if (r.dataset.path === path) {
                const statusCell = r.querySelector('.status-cell');
                statusCell.innerHTML = `<span style="color:var(--text-muted)">Queued...</span>`;
            }
        });
    });

    await window.triggerRender(encodeURIComponent(nextPath));
}

browseBtn.addEventListener('click', async () => {
    try {
        const res = await fetch(`${API_URL}/api/browse`);
        const data = await res.json();
        if (data.path) {
            pathInput.value = data.path;
            triggerScan(data.path);
        }
    } catch (e) {
        showToast("Could not open folder picker.", "error");
    }
});

pathInput.addEventListener('change', () => {
    if (pathInput.value) triggerScan(pathInput.value);
});

// Disclaimer file upload handler
document.getElementById('disclaimer-file').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file) return;

    const workspacePath = pathInput.value;
    if (!workspacePath) {
        showToast('Please select a workspace folder first!', "warning");
        e.target.value = '';
        return;
    }

    const formData = new FormData();
    formData.append('folder_path', workspacePath);
    formData.append('file', file);

    try {
        const res = await fetch(`${API_URL}/api/upload-disclaimer`, {
            method: 'POST',
            body: formData
        });

        const data = await res.json();
        if (res.ok) {
            showToast(`Disclaimer image selected! It will be applied to all videos.`, "success");
        } else {
            showToast(`Upload failed: ${data.detail || 'Unknown error'}`, "error");
        }
    } catch (e) {
        showToast(`Upload error: ${e.message}`, "error");
    } finally {
        e.target.value = ''; // Reset file input
    }
});

async function triggerScan(path) {
    if (!path) return;

    projectsList.innerHTML = '<tr><td colspan="4" style="text-align:center; padding:20px;">Scanning...</td></tr>';

    try {
        const res = await fetch(`${API_URL}/api/scan`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path })
        });
        const data = await res.json();
        currentFolders = data.folders || [];
        renderProjects(currentFolders);
    } catch (e) {
        projectsList.innerHTML = `<tr class="empty-state"><td colspan="4">Scan Failed: ${e.message}</td></tr>`;
    }
}

function renderProjects(folders) {
    projectsList.innerHTML = '';
    projectCount.textContent = `${folders.length} Found`;

    if (folders.length === 0) {
        projectsList.innerHTML = '<tr class="empty-state"><td colspan="5">No valid video projects found in this directory.</td></tr>';
        return;
    }

    folders.forEach(folder => {
        const tr = document.createElement('tr');
        tr.dataset.path = folder.path; // Store for finding row later

        const assets = folder.assets;
        const icon = (isActive, faClass) =>
            `<div class="icon-badge ${isActive ? 'active' : ''}" title="${faClass}"><i class="fa-solid ${faClass}"></i></div>`;

        // Two-part asset validation display
        const audioGroup = `
            <div class="asset-group">
                ${icon(assets.script, 'fa-file-lines')}
                ${icon(assets.audio, 'fa-volume-high')}
            </div>
        `;

        const visualGroup = `
            <div class="asset-group">
                ${icon(assets.background, 'fa-image')}
                ${icon(assets.images, 'fa-images')}
                ${icon(assets.videos, 'fa-film')}
            </div>
        `;

        tr.innerHTML = `
            <td>
                <input type="checkbox" class="project-checkbox" data-path="${folder.path}" 
                ${folder.status === 'Ready' ? 'checked' : (folder.status === 'Already Created' ? '' : 'disabled')}>
            </td>
            <td>
                <strong>${folder.name}</strong><br>
                <small style="color:var(--text-muted);">${folder.path}</small>
            </td>
            <td>
                <div class="asset-icons">
                    ${audioGroup}
                    <div class="asset-divider"></div>
                    ${visualGroup}
                </div>
            </td>
            <td class="status-cell">
                <span class="${folder.status === 'Ready' ? 'status-ready' : (folder.status === 'Already Created' ? 'status-created' : 'status-missing')}">
                    ${folder.status}
                </span>
            </td>
            <td>
                <button class="action-btn render-btn" onclick="triggerRender('${encodeURIComponent(folder.path)}')" 
                ${folder.status !== 'Ready' ? 'disabled style="opacity:0.5;cursor:not-allowed;"' : ''}>
                    <i class="fa-solid fa-clapperboard"></i> Create
                </button>
            </td>
        `;
        projectsList.appendChild(tr);
    });
}

// Client-side natural sort helper
function naturalSort(a, b) {
    const re = /([0-9]+)/g;
    const aParts = String(a).split(re);
    const bParts = String(b).split(re);

    for (let i = 0; i < Math.max(aParts.length, bParts.length); i++) {
        const aPart = aParts[i] || "";
        const bPart = bParts[i] || "";

        const aIsNum = !isNaN(aPart) && aPart !== "";
        const bIsNum = !isNaN(bPart) && bPart !== "";

        if (aIsNum && bIsNum) {
            const diff = parseInt(aPart) - parseInt(bPart);
            if (diff !== 0) return diff;
        } else if (aPart.toLowerCase() !== bPart.toLowerCase()) {
            return aPart.toLowerCase().localeCompare(bPart.toLowerCase());
        }
    }
    return 0;
}

window.sortTable = (column) => {
    if (sortState.column === column) {
        sortState.ascending = !sortState.ascending;
    } else {
        sortState.column = column;
        sortState.ascending = true;
    }

    currentFolders.sort((a, b) => {
        let valA = a[column];
        let valB = b[column];

        let result = 0;
        if (column === 'name') {
            result = naturalSort(valA, valB);
        } else {
            result = String(valA).localeCompare(String(valB));
        }

        return sortState.ascending ? result : -result;
    });

    // Update icons in headers
    document.querySelectorAll('.sortable-header i').forEach(icon => {
        icon.className = 'fa-solid fa-sort sort-icon';
    });

    const activeHeader = document.querySelector(`.sortable-header[onclick*="${column}"]`);
    if (activeHeader) {
        const icon = activeHeader.querySelector('i');
        icon.className = `fa-solid fa-sort-${sortState.ascending ? 'up' : 'down'} sort-icon`;
        icon.style.opacity = '1';
    }

    renderProjects(currentFolders);
};

window.triggerRender = async (encodedPath) => {
    const path = decodeURIComponent(encodedPath);

    // Check if another is running
    if (activeFolder) {
        return showToast("Please wait for the current render to finish.", "warning");
    }

    const voice = modelSelect.value;
    const resolution = document.getElementById('resolution').value;
    const useGpu = document.getElementById('gpu-toggle').checked;
    const overwrite = document.getElementById('overwrite-toggle').checked;
    const addSubtitles = document.getElementById('subtitle-toggle').checked;
    const cleanup = document.getElementById('cleanup-toggle').checked;
    const addDisclaimer = document.getElementById('disclaimer-toggle').checked;
    const disclaimerDuration = parseInt(document.getElementById('disclaimer-duration').value) || 3;
    const highlightWords = document.getElementById('highlight-toggle').checked;
    const imageMode = document.getElementById('image-mode').value;
    const imageDuration = parseInt(document.getElementById('image-duration').value) || 5;

    if (!voice) return showToast("Please select a Voice Model first!", "warning");

    // UI Updates
    activeFolder = path; // Set active
    startTime = Date.now();

    // UI Timer Update Loop (independent of backend events for smooth seconds)
    if (timerInterval) clearInterval(timerInterval);
    timerInterval = setInterval(() => {
        const rows = document.querySelectorAll('#projects-list tr');
        let targetRow = null;
        rows.forEach(r => { if (r.dataset.path === activeFolder) targetRow = r; });

        if (targetRow) {
            const timerEl = targetRow.querySelector('.inline-timer');
            if (timerEl) {
                timerEl.textContent = formatTime(Date.now() - startTime);
            }
        }
    }, 1000);

    // Find row and change button
    const rows = document.querySelectorAll('#projects-list tr');
    let targetRow = null;
    rows.forEach(r => { if (r.dataset.path === path) targetRow = r; });

    if (targetRow) {
        const btn = targetRow.querySelector('.action-btn');
        btn.innerHTML = `<i class="fa-solid fa-stop"></i> Stop`;
        btn.classList.remove('render-btn');
        btn.classList.add('stop-btn');
        btn.onclick = () => triggerStop();

        const statusCell = targetRow.querySelector('.status-cell');
        statusCell.innerHTML = `<span style="color:var(--warning)">Queuing...</span>`;
    }

    try {
        const res = await fetch(`${API_URL}/api/render`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                folder_path: path,
                voice: voice,
                resolution: resolution,
                use_gpu: useGpu,
                overwrite: overwrite,
                add_subtitles: addSubtitles,
                highlight_words: highlightWords,
                cleanup: cleanup,
                add_disclaimer: addDisclaimer,
                disclaimer_duration: disclaimerDuration,
                image_mode: imageMode,
                image_duration: imageDuration,
                client_id: clientId
            })
        });

        const data = await res.json();
        // If "started", we wait for WS updates
        if (data.status !== "started") {
            // throw new Error(data.detail || "Failed to start");
        }
    } catch (e) {
        showToast("Run Error: " + e.message, "error");
        activeFolder = null;
    }
};

window.triggerStop = async () => {
    if (!confirm("Stop rendering? This will cancel the process.")) return;

    try {
        await fetch(`${API_URL}/api/stop`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ client_id: clientId })
        });
        // WS will send "Stopped by user" which updates UI
    } catch (e) {
        console.error("Stop failed", e);
    }
};

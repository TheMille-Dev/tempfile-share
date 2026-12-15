// TempFile Share - Frontend JavaScript (Cyberpunk/Terminal Aesthetic)
(function() {
    'use strict';

    // DOM elements
    const form = document.getElementById('uploadForm');
    const fileInput = document.getElementById('fileInput');
    const fileLabel = document.querySelector('.file-label');
    const submitBtn = document.getElementById('submitBtn');
    const btnText = submitBtn.querySelector('.btn-text');
    const btnLoading = submitBtn.querySelector('.btn-loading');
    const errorDiv = document.getElementById('error');
    const resultDiv = document.getElementById('result');
    const accessCodeEl = document.getElementById('accessCode');
    const downloadLinkEl = document.getElementById('downloadLink');
    const fileNameEl = document.getElementById('fileName');
    const fileSizeEl = document.getElementById('fileSize');
    const expiresAtEl = document.getElementById('expiresAt');
    const testLink = document.getElementById('testLink');

    // Config from form data attributes
    const MAX_SIZE_BYTES = Number(form.dataset.maxSize);
    const MAX_SIZE_MB = MAX_SIZE_BYTES / 1048576;

    document.querySelector('#receive').addEventListener('submit', event => {
        event.preventDefault();
        location.assign('/d/' + encodeURIComponent(document.querySelector('#code').value));
    });

    // State
    let selectedFile = null;

    // Initialize
    init();

    function init() {
        setupFileDrop();
        setupFormSubmit();
    }

    function setupFileDrop() {
        // Click to select
        fileLabel.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                fileInput.click();
            }
        });

        // Drag and drop
        ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(eventName => {
            fileLabel.addEventListener(eventName, preventDefaults, false);
        });

        ['dragenter', 'dragover'].forEach(eventName => {
            fileLabel.addEventListener(eventName, highlight, false);
        });

        ['dragleave', 'drop'].forEach(eventName => {
            fileLabel.addEventListener(eventName, unhighlight, false);
        });

        fileLabel.addEventListener('drop', handleDrop, false);
        fileInput.addEventListener('change', handleFileSelect);
    }

    function preventDefaults(e) {
        e.preventDefault();
        e.stopPropagation();
    }

    function highlight(e) {
        fileLabel.classList.add('drag-over');
    }

    function unhighlight(e) {
        fileLabel.classList.remove('drag-over');
    }

    function handleDrop(e) {
        const files = e.dataTransfer.files;
        if (!submitBtn.disabled && files.length === 1) {
            fileInput.files = files;
            handleFileSelect({ target: fileInput });
        }
    }

    function handleFileSelect(e) {
        const file = e.target.files[0];
        selectedFile = null;
        hideResult();
        if (!file) return;

        // Validate size
        if (file.size > MAX_SIZE_BYTES) {
            showError(`File too large. Maximum size is ${MAX_SIZE_MB} MB.`);
            fileInput.value = '';
            updateFileLabel('');
            return;
        }

        selectedFile = file;
        updateFileLabel(file.name);
        hideError();
    }

    function updateFileLabel(name) {
        const span = document.querySelector('#selection');
        if (name) {
            fileLabel.classList.add('has-file');
            span.textContent = name;
        } else {
            fileLabel.classList.remove('has-file');
            span.textContent = 'Choose a file or drag & drop here';
        }
    }

    function setupFormSubmit() {
        form.addEventListener('submit', async (e) => {
            e.preventDefault();

            if (!selectedFile) {
                showError('Please select a file first.');
                return;
            }

            setLoading(true);
            hideError();
            hideResult();

            const formData = new FormData();
            formData.append('file', selectedFile);
            formData.append('ttl_hours', document.getElementById('ttlInput').value);

            try {
                const response = await fetch('/upload', {
                    method: 'POST',
                    body: formData
                });

                const data = await response.json();

                if (!response.ok) {
                    throw new Error(data.error || 'Upload failed');
                }

                showResult(data);
            } catch (err) {
                showError(err.message);
            } finally {
                setLoading(false);
            }
        });
    }

    function setLoading(loading) {
        submitBtn.disabled = loading;
        fileInput.disabled = loading;
        btnText.classList.toggle('hidden', loading);
        btnLoading.classList.toggle('hidden', !loading);
        document.body.classList.toggle('scanning', loading);
    }

    function showResult(data) {
        accessCodeEl.textContent = data.access_code;
        downloadLinkEl.textContent = data.download_url;
        fileNameEl.textContent = data.original_name;
        fileSizeEl.textContent = formatBytes(data.size);
        expiresAtEl.textContent = new Date(data.expires_at).toLocaleString();

        // Update test link
        if (testLink) {
            testLink.href = data.download_url;
        }

        resultDiv.classList.remove('hidden');
        resultDiv.classList.add('visible');
        resultDiv.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function hideResult() {
        resultDiv.classList.remove('visible');
        resultDiv.classList.add('hidden');
    }

    function showError(message) {
        errorDiv.textContent = message;
        errorDiv.classList.remove('hidden');
    }

    function hideError() {
        errorDiv.classList.add('hidden');
    }

    function formatBytes(bytes) {
        if (bytes === 0) return '0 Bytes';
        const k = 1024;
        const sizes = ['Bytes', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
    }

    for (const [id, source] of [['copyCode', accessCodeEl], ['copyLink', downloadLinkEl]]) {
        document.getElementById(id).addEventListener('click', async () => {
            try {
                await navigator.clipboard.writeText(source.textContent);
                showToast('Copied');
            } catch {
                showError('Clipboard unavailable. Select the text and copy it manually.');
            }
        });
    }

    function showToast(message) {
        // Remove existing toast
        const existing = document.querySelector('.toast');
        if (existing) existing.remove();

        const toast = document.createElement('div');
        toast.className = 'toast';
        toast.textContent = message;
        document.body.appendChild(toast);

        // Animate in
        requestAnimationFrame(() => toast.classList.add('show'));

        // Remove after 3 seconds
        setTimeout(() => {
            toast.classList.remove('show');
            setTimeout(() => toast.remove(), 300);
        }, 3000);
    }
})();
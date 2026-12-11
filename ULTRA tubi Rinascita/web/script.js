// web/script.js

// --- Global State & Element Refs ---
let expandedState = {}, daFareOverrides = {}, allTubeData = [], unmatchedIgsFiles = [], zzxValidationIssues = [];
let lastIgsWarningSignature = '';
let hideQuantityOnlyIgsWarnings = false;
let quantityIgsPopupDismissed = false;
let missingIgsConversionInProgress = false;
let suppressNextIgsAlert = false;
let lastZzxWarningSignature = '';
let nestingRenderSequence = 0;
let nestingResultCache = new Map();
let nestingLoadingGroups = new Set();
let nestingAggressiveGroups = new Set();
let nestingProgressByTube = new Map();
let nestingActiveGenerationByTube = new Map();
let nestingErrorByTube = new Map();
let nestingRodToleranceMm = 1.0;
let nestingCacheResetEpoch = 0;
let nestingSettingsKey = 'gap:2|tolerance:1|algorithm:current|full-rod-v3';
let uiPreferences = {
    sorting: {},
    columnWidths: {},
    databaseCollapsedRipiani: {},
    databaseCollapsedLocations: {},
    showUnlockedRodsDefault: true,
    showUnlockedRodsByTube: {},
    tubeGroupSort: 'name-asc'
};
let mainContainer, historyContainer, mainViewBtn, historyViewBtn;
let tubeDatabaseContainer, databaseViewBtn, tubeDatabaseList, tubeDatabaseStatus;
let dbFilterMisura, dbFilterSpessore, dbFilterForma, dbFilterMateriale, dbFilterFinitura, dbFilterCodice;
let dbListViewBtn, dbPanelViewBtn;
let dbTubeModal, dbTubeModalTitle, dbTubeModalSource, dbModalMisura, dbModalSpessore, dbModalMateriale, dbModalFinitura;
let dbModalQuantita, dbModalTargetSection, dbModalTargetLocation, dbModalTargetRipiano, dbModalNewRipiano;
let dbTubeModalConfirm, dbTubeModalCancel, dbTubeModalClose;
let inventoryUseModal, inventoryUsePosition, inventoryUseNote, inventoryUseConfirm, inventoryUseCancel, inventoryUseClose;
let summaryModal, thresholdSlider, thresholdValue, summaryPreview, generateFileBtn, generatePrintBtn;
let debugModal;
let searchDimInput, searchSpInput, searchMatSelect, searchFinSelect, searchBtn;
let searchModal, searchResult, closeSearchBtn;
let historyList, startDateInput, endDateInput, lastCheckedCheckbox = null;
let isCtrlPressed = false;
let isShiftPressed = false;
let tubeDatabaseRows = [];
let dbOrderSelected = new Set();
let tubeDatabaseDebug = {};
let tubeDatabaseLocations = [];
let tubeDatabaseTargets = [];
let tubeDatabaseMode = 'list';
let tubeDatabaseSort = { key: 'misura', dir: 'asc' };
let dbCollapsedRipiani = {};
let dbCollapsedLocations = {};
let dbCurrentOperation = null;
let lockedRods = {};
let lockedRodExportSettingsSignature = '';
let lastZzxDragFailureReason = null;

// Diagnostic build: persist webview-side events even if the native drag API
// never starts. This deliberately does not await logging before starting a
// drag, so it cannot consume the mouse gesture.
function traceZzxDrag(eventName, data = {}) {
    const payload = { event: eventName, ...data };
    console.log('[ZZX DRAG TRACE]', payload);
    try {
        const send = window.pywebview?.api?.log_zzx_drag_event;
        if (typeof send === 'function') {
            Promise.resolve(send(payload)).catch(error => {
                console.error('[ZZX DRAG TRACE] Failed to save JS event', error);
            });
        } else {
            console.warn('[ZZX DRAG TRACE] Python trace API not yet available');
        }
    } catch (error) {
        console.error('[ZZX DRAG TRACE] Exception while tracing', error);
    }
}

const lockedRodExportInProgress = new Set();

function exportSettingsSignature(config) {
    // All settings that change ZZX contents. Display-only settings are omitted.
    const keys = [
        'nested_zzx_output_dir', 'nesting_gap_mm',
        'nesting_rod_tolerance_mm', 'nested_text_marking_enabled',
        'nested_text_marking_height_mm', 'nested_text_marking_min_height_mm',
        'nested_round_text_head_motion_enabled',
        'nested_round_tip_marking_enabled', 'nested_round_tip_marking_mode',
        'nested_round_tip_marking_length_mm'
    ];
    return JSON.stringify(keys.map(key => config?.[key] ?? null));
}

function lockedRodExportSignature(rod) {
    if (!rod) return '';
    return JSON.stringify({
        settings: lockedRodExportSettingsSignature,
        pieces: (rod.segments || []).map(segment => {
            const pose = segment.nestPlacement || {};
            return [
                segment.instanceKey,
                segment.currentFilePath || segment.filePath || '',
                segment.length,
                segment.segmentHandle ?? null,
                pose.z_start ?? null, pose.z_end ?? null,
                pose.axial_rotation_degrees ?? null,
                !!pose.reversed_end_for_end,
                !!pose.common_line_before, !!pose.common_line_after,
                pose.gap_before_mm ?? null, pose.overlap_before_mm ?? null,
            ];
        })
    });
}

function lockedRodExportStatus(rod) {
    const exported = rod?.zzxExport;
    if (!exported?.path) return 'none';
    if (exported.archived) return 'archived';
    return exported.signature === lockedRodExportSignature(rod) ? 'ready' : 'stale';
}

function lockedRodExportSnapshot(rod) {
    return (rod?.segments || []).map(segment => ({
        instanceKey: segment.instanceKey,
        nestPlacement: structuredClone(segment.nestPlacement),
        filePath: segment.currentFilePath || segment.filePath || '',
    }));
}

let availableSegmentMap = new Map();
let currentPieceMap = new Map();
let currentPieceByLogicalKey = new Map();
let draggedSegment = null;
let pendingInventoryRod = null;
let settingsModal, settingsDaFarePath, settingsInventoryXlsxPath, settingsDocxOutputDir;
let settingsIgnoreInput, settingsIgnoreList;
let settingsIgnoredFolders = [];
let lockColors = { unlocked: '#dc3545', locked: '#198754' };
let nestingDebugEnabled = true;
let nestingRotationVisualizationEnabled = false;
let inventoryExportModal, inventoryExportIncludeMissing;
let orderPriorityModal, orderPrioritySearch, orderPrioritySelectAll, orderPriorityRowsContainer;
let orderPriorityStatus, orderPriorityRows = [];
let orderPriorityDraft = new Map();
let orderPrioritySelected = new Set();

const settingsPathFieldIds = {
    da_fare_path: 'settings-da-fare-path',
    inventory_xlsx_path: 'settings-inventory-xlsx-path',
    database_tubi_dir: 'settings-database-tubi-dir',
    codici_tubi_path: 'settings-codici-tubi-path',
    docx_output_dir: 'settings-docx-output-dir',
    summary_txt_output_dir: 'settings-summary-txt-output-dir',
    summary_docx_output_dir: 'settings-summary-docx-output-dir',
    tt_docx_output_dir: 'settings-tt-docx-output-dir',
    adhoc_docx_output_dir: 'settings-adhoc-docx-output-dir',
    codes_docx_output_dir: 'settings-codes-docx-output-dir',
    inventory_xlsx_output_dir: 'settings-inventory-xlsx-output-dir',
    order_txt_output_dir: 'settings-order-txt-output-dir',
    nested_zzx_output_dir: 'settings-nested-zzx-output-dir',
    inventory_request_folder: 'settings-inventory-request-folder',
};


// --- Main Setup ---
window.addEventListener('pywebviewready', function() {
    console.log("PyWebView is ready!");
    
    // Assign all element references from the DOM
    mainContainer = document.getElementById('tube-list-container');
    historyContainer = document.getElementById('history-container');
    tubeDatabaseContainer = document.getElementById('tube-database-container');
    tubeDatabaseList = document.getElementById('tube-database-list');
    tubeDatabaseStatus = document.getElementById('tube-database-status');
    historyList = document.getElementById('history-list');
    mainViewBtn = document.getElementById('main-view-btn');
    historyViewBtn = document.getElementById('history-view-btn');
    databaseViewBtn = document.getElementById('database-view-btn');
    summaryModal = document.getElementById('summary-modal');
    thresholdSlider = document.getElementById('threshold-slider');
    thresholdValue = document.getElementById('threshold-value');
    summaryPreview = document.getElementById('summary-preview');
    generateFileBtn = document.getElementById('generate-file-btn');
    generatePrintBtn = document.getElementById('generate-print-btn');
    startDateInput = document.getElementById('start-date');
    endDateInput = document.getElementById('end-date');


debugModal = document.getElementById('debug-modal');

// Inventory search refs
searchDimInput = document.getElementById('search-dimensione');
searchSpInput = document.getElementById('search-spessore');
searchMatSelect = document.getElementById('search-materiale');
searchFinSelect = document.getElementById('search-finitura');
searchBtn = document.getElementById('search-btn');

// Tube database refs
dbFilterMisura = document.getElementById('db-filter-misura');
dbFilterSpessore = document.getElementById('db-filter-spessore');
dbFilterForma = document.getElementById('db-filter-forma');
dbFilterMateriale = document.getElementById('db-filter-materiale');
dbFilterFinitura = document.getElementById('db-filter-finitura');
dbFilterCodice = document.getElementById('db-filter-codice');
dbListViewBtn = document.getElementById('db-list-view-btn');
dbPanelViewBtn = document.getElementById('db-panel-view-btn');

dbTubeModal = document.getElementById('db-tube-modal');
dbTubeModalTitle = document.getElementById('db-tube-modal-title');
dbTubeModalSource = document.getElementById('db-tube-modal-source');
dbModalMisura = document.getElementById('db-modal-misura');
dbModalSpessore = document.getElementById('db-modal-spessore');
dbModalMateriale = document.getElementById('db-modal-materiale');
dbModalFinitura = document.getElementById('db-modal-finitura');
dbModalQuantita = document.getElementById('db-modal-quantita');
dbModalTargetSection = document.getElementById('db-modal-target-section');
dbModalTargetLocation = document.getElementById('db-modal-target-location');
dbModalTargetRipiano = document.getElementById('db-modal-target-ripiano');
dbModalNewRipiano = document.getElementById('db-modal-new-ripiano');
dbTubeModalConfirm = document.getElementById('db-tube-modal-confirm');
dbTubeModalCancel = document.getElementById('db-tube-modal-cancel');
dbTubeModalClose = document.getElementById('db-tube-modal-close');

inventoryUseModal = document.getElementById('inventory-use-modal');
inventoryUsePosition = document.getElementById('inventory-use-position');
inventoryUseNote = document.getElementById('inventory-use-note');
inventoryUseConfirm = document.getElementById('inventory-use-confirm');
inventoryUseCancel = document.getElementById('inventory-use-cancel');
inventoryUseClose = document.getElementById('inventory-use-close');

settingsModal = document.getElementById('settings-modal');
settingsDaFarePath = document.getElementById('settings-da-fare-path');
settingsInventoryXlsxPath = document.getElementById('settings-inventory-xlsx-path');
settingsDocxOutputDir = document.getElementById('settings-docx-output-dir');
settingsIgnoreInput = document.getElementById('settings-ignore-input');
settingsIgnoreList = document.getElementById('settings-ignore-list');
inventoryExportModal = document.getElementById('inventory-export-modal');
inventoryExportIncludeMissing = document.getElementById('inventory-export-include-missing');
orderPriorityModal = document.getElementById('order-priority-modal');
orderPrioritySearch = document.getElementById('order-priority-search');
orderPrioritySelectAll = document.getElementById('order-priority-select-all');
orderPriorityRowsContainer = document.getElementById('order-priority-rows');
orderPriorityStatus = document.getElementById('order-priority-status');

// Search modal refs
searchModal = document.getElementById('search-modal');
searchResult = document.getElementById('search-result');
closeSearchBtn = document.getElementById('close-search-btn');

    // Attach all event listeners
    document.getElementById('refresh-button').addEventListener('click', loadTubeData);
    document.getElementById('igs-to-zzx-btn')?.addEventListener('click', () => convertIgsFileToZzx('files'));
    document.getElementById('igs-folder-to-zzx-btn')?.addEventListener('click', () => convertIgsFileToZzx('folder'));
    document.getElementById('summary-btn').addEventListener('click', openSummaryModal);
    document.getElementById('close-summary-btn').addEventListener('click', closeSummaryModal);
    document.getElementById('settings-btn')?.addEventListener('click', openSettingsModal);
    document.getElementById('debug-btn').addEventListener('click', showDebugModal);
    const ttDocxBtn = document.getElementById('tt-docx-btn');
    if (ttDocxBtn) ttDocxBtn.addEventListener('click', () => generateTTDocxFromSelection(false));
    document.getElementById('tt-docx-merged-btn')?.addEventListener(
        'click', () => generateTTDocxFromSelection(true)
    );
    document.getElementById('close-debug-btn').addEventListener('click', closeDebugModal);

// Search listeners
if (searchBtn) searchBtn.addEventListener('click', runInventorySearch);
const searchEnterHandler = (e) => {
    if (e.key === 'Enter') {
        e.preventDefault();
        runInventorySearch();
    }
};
if (searchDimInput) searchDimInput.addEventListener('keydown', searchEnterHandler);
if (searchSpInput) searchSpInput.addEventListener('keydown', searchEnterHandler);
if (searchMatSelect) searchMatSelect.addEventListener('keydown', searchEnterHandler);
if (searchFinSelect) searchFinSelect.addEventListener('keydown', searchEnterHandler);
if (closeSearchBtn) closeSearchBtn.addEventListener('click', closeSearchModal);

// Close modals by clicking outside
if (summaryModal) summaryModal.addEventListener('mousedown', (e) => { if (e.target === summaryModal) closeSummaryModal(); });
if (debugModal) debugModal.addEventListener('mousedown', (e) => { if (e.target === debugModal) closeDebugModal(); });
if (searchModal) searchModal.addEventListener('mousedown', (e) => { if (e.target === searchModal) closeSearchModal(); });

    thresholdSlider.addEventListener('input', handleSliderChange);
    generateFileBtn.addEventListener('click', generateSummaryFile);
    if (generatePrintBtn) generatePrintBtn.addEventListener('click', generateSummaryDocx);
    mainViewBtn.addEventListener('click', showMainView);
    historyViewBtn.addEventListener('click', showHistoryView);
    if (databaseViewBtn) databaseViewBtn.addEventListener('click', showTubeDatabaseView);
    document.getElementById('db-refresh-btn')?.addEventListener('click', loadTubeDatabase);
    document.getElementById('db-import-btn')?.addEventListener('click', importTubeDatabase);
    document.getElementById('db-validate-btn')?.addEventListener('click', validateTubeDatabase);
    document.getElementById('db-apply-filters-btn')?.addEventListener('click', loadTubeDatabase);
    document.getElementById('db-clear-filters-btn')?.addEventListener('click', clearTubeDatabaseFilters);
    document.getElementById('db-add-scaffolding-btn')?.addEventListener('click', addTubeDatabaseScaffolding);
    document.getElementById('db-expand-all-scaff-btn')?.addEventListener('click', () => setAllDatabaseLocationsCollapsed(false));
    document.getElementById('db-collapse-all-scaff-btn')?.addEventListener('click', () => setAllDatabaseLocationsCollapsed(true));
    document.getElementById('db-expand-all-ripiani-btn')?.addEventListener('click', () => setAllDatabaseRipianiCollapsed(false));
    document.getElementById('db-collapse-all-ripiani-btn')?.addEventListener('click', () => setAllDatabaseRipianiCollapsed(true));
    document.getElementById('db-import-codes-btn')?.addEventListener('click', importTubeCodes);
    document.getElementById('db-add-code-btn')?.addEventListener('click', addManualTubeCode);
    document.getElementById('db-fast-receive-btn')?.addEventListener('click', () => openFastTubeModal('receive'));
    document.getElementById('db-fast-order-btn')?.addEventListener('click', () => openFastTubeModal('order'));
    document.getElementById('fast-tube-close')?.addEventListener('click', closeFastTubeModal);
    document.getElementById('fast-tube-cancel')?.addEventListener('click', closeFastTubeModal);
    document.getElementById('fast-tube-add-row')?.addEventListener('click', () => addFastTubeRow());
    document.getElementById('fast-tube-confirm')?.addEventListener('click', submitFastTubeList);
    document.getElementById('fast-tube-location')?.addEventListener('change', populateFastTubeShelves);
    document.getElementById('fast-tube-rows')?.addEventListener('keydown', handleFastTubeKeydown);
    document.getElementById('fast-tube-rows')?.addEventListener('click', handleFastTubeRowClick);
    document.getElementById('fast-tube-modal')?.addEventListener('mousedown', event => {
        if (event.target.id === 'fast-tube-modal') closeFastTubeModal();
    });
    document.getElementById('fast-tube-modal')?.addEventListener('keydown', event => {
        if (event.key === 'Escape') { event.preventDefault(); closeFastTubeModal(); }
    });
    document.getElementById('db-codes-docx-btn')?.addEventListener('click', generateTubeCodesDocx);
    document.getElementById('db-multi-location-docx-btn')?.addEventListener('click', generateMultiLocationTubesDocx);
    document.getElementById('db-export-xlsx-btn')?.addEventListener('click', openInventoryExportModal);
    document.getElementById('db-order-priorities-btn')?.addEventListener('click', openOrderPriorityModal);
    document.getElementById('db-order-txt-btn')?.addEventListener('click', generateTubeOrderTxt);
    document.getElementById('db-order-select-visible')?.addEventListener('change', selectVisibleTubeOrders);
    document.getElementById('db-order-add-selected')?.addEventListener('click', () => updateSelectedTubeOrders('add'));
    document.getElementById('db-order-remove-selected')?.addEventListener('click', () => updateSelectedTubeOrders('remove'));
    tubeDatabaseContainer?.addEventListener('change', handleTubeOrderSelectionChange);
    document.getElementById('adhoc-docx-btn')?.addEventListener('click', generateAdhocDocx);
    document.getElementById('adhoc-reset-btn')?.addEventListener('click', resetAdhocBaseline);
    if (dbListViewBtn) dbListViewBtn.addEventListener('click', () => setTubeDatabaseMode('list'));
    if (dbPanelViewBtn) dbPanelViewBtn.addEventListener('click', () => setTubeDatabaseMode('panel'));
    if (dbTubeModalConfirm) dbTubeModalConfirm.addEventListener('click', submitTubeDatabaseOperation);
    if (dbTubeModalCancel) dbTubeModalCancel.addEventListener('click', closeTubeDatabaseModal);
    if (dbTubeModalClose) dbTubeModalClose.addEventListener('click', closeTubeDatabaseModal);
    if (dbTubeModal) dbTubeModal.addEventListener('mousedown', (e) => { if (e.target === dbTubeModal) closeTubeDatabaseModal(); });
    if (inventoryUseConfirm) inventoryUseConfirm.addEventListener('click', confirmInventoryUse);
    if (inventoryUseCancel) inventoryUseCancel.addEventListener('click', closeInventoryUseModal);
    if (inventoryUseClose) inventoryUseClose.addEventListener('click', closeInventoryUseModal);
    if (inventoryUseModal) inventoryUseModal.addEventListener('mousedown', (e) => { if (e.target === inventoryUseModal) closeInventoryUseModal(); });
    document.getElementById('settings-close')?.addEventListener('click', closeSettingsModal);
    document.getElementById('settings-cancel')?.addEventListener('click', closeSettingsModal);
    document.getElementById('settings-save')?.addEventListener('click', saveSettings);
    document.getElementById('settings-ignore-add')?.addEventListener('click', addIgnoredFolderFromInput);
    if (settingsIgnoreInput) settingsIgnoreInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            addIgnoredFolderFromInput();
        }
    });
    if (settingsIgnoreList) settingsIgnoreList.addEventListener('click', handleIgnoredFolderClick);
    if (settingsModal) {
        settingsModal.addEventListener('mousedown', (e) => { if (e.target === settingsModal) closeSettingsModal(); });
        settingsModal.querySelectorAll('[data-settings-picker]').forEach(button => {
            button.addEventListener('click', () => pickSettingsPath(button));
        });
        settingsModal.querySelectorAll('[data-settings-category]').forEach(button => {
            button.addEventListener('click', () => setSettingsCategory(button.dataset.settingsCategory));
        });
    }
    document.getElementById('inventory-export-close')?.addEventListener('click', closeInventoryExportModal);
    document.getElementById('inventory-export-cancel')?.addEventListener('click', closeInventoryExportModal);
    document.getElementById('inventory-export-confirm')?.addEventListener('click', generateTubeInventoryXlsx);
    if (inventoryExportModal) inventoryExportModal.addEventListener('mousedown', (e) => { if (e.target === inventoryExportModal) closeInventoryExportModal(); });
    document.getElementById('order-priority-close')?.addEventListener('click', closeOrderPriorityModal);
    document.getElementById('order-priority-cancel')?.addEventListener('click', closeOrderPriorityModal);
    document.getElementById('order-priority-save')?.addEventListener('click', saveOrderPriorities);
    document.getElementById('order-priority-apply-bulk')?.addEventListener('click', applyBulkOrderPriority);
    if (orderPrioritySearch) orderPrioritySearch.addEventListener('input', renderOrderPriorityRows);
    if (orderPrioritySelectAll) orderPrioritySelectAll.addEventListener('change', toggleAllVisibleOrderPriorities);
    if (orderPriorityRowsContainer) orderPriorityRowsContainer.addEventListener('change', handleOrderPriorityRowChange);
    if (orderPriorityModal) orderPriorityModal.addEventListener('mousedown', (e) => { if (e.target === orderPriorityModal) closeOrderPriorityModal(); });
    if (dbModalTargetLocation) dbModalTargetLocation.addEventListener('change', populateTargetRipiani);
    [dbFilterMisura, dbFilterSpessore, dbFilterForma, dbFilterMateriale, dbFilterFinitura, dbFilterCodice].forEach(el => {
        if (!el) return;
        el.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                loadTubeDatabase();
            }
        });
        if (el.tagName === 'SELECT') el.addEventListener('change', loadTubeDatabase);
    });
    
    // History specific listeners
    startDateInput.addEventListener('change', showHistoryView);
    endDateInput.addEventListener('change', showHistoryView);
    document.getElementById('clear-filter-btn').addEventListener('click', () => {
        startDateInput.value = '';
        endDateInput.value = '';
        showHistoryView();
    });
    document.getElementById('remove-selected-btn').addEventListener('click', removeSelectedHistory);
    document.getElementById('remove-all-btn').addEventListener('click', removeAllHistory);

    // Delegated listeners for dynamic content
    mainContainer.addEventListener('click', handleContainerClick);
    mainContainer.addEventListener('change', event => {
        if (event.target?.id !== 'tube-group-sort') return;
        uiPreferences.tubeGroupSort = event.target.value;
        saveUiState();
        renderUI();
    });
    mainContainer.addEventListener('dblclick', handleContainerDblClick);
    // The green ZZX button is a pure drag handle (normal click is a no-op).
    // Start native OLE drag on pointerDOWN, while LButton is certainly held.
    // Waiting for pointermove plus an async pywebview API call can begin after
    // Chromium has lost capture or the button has been released.
    mainContainer.addEventListener('pointerdown', handleLockedZzxPointerDown, true);
    // Capture on document as well: proves whether a click reaches the page
    // but misses the green-button handler / dynamic container.
    document.addEventListener('pointerdown', event => {
        const candidate = event.target?.closest?.('.zzx-export-button');
        if (candidate) {
            traceZzxDrag('document_pointerdown', {
                button: event.button, pointerType: event.pointerType,
                shiftKey: event.shiftKey, targetClass: candidate.className,
                rodId: candidate.dataset.rodId
            });
        }
    }, true);
    traceZzxDrag('listeners_registered', {
        apiAvailable: typeof window.pywebview?.api?.drag_locked_rod_export === 'function'
    });
    mainContainer.addEventListener('dragstart', handleSegmentDragStart);
    mainContainer.addEventListener('dragend', handleSegmentDragEnd);
    mainContainer.addEventListener('dragover', handleRodDragOver);
    mainContainer.addEventListener('drop', handleRodDrop);
    historyContainer.addEventListener('click', handleHistoryContainerClick);
    historyContainer.addEventListener('dblclick', handleContainerDblClick);
    if (tubeDatabaseContainer) tubeDatabaseContainer.addEventListener('click', handleTubeDatabaseClick);
    mainContainer.addEventListener('mousedown', handleResizeMouseDown);
    
    // Listen for guarded action keys globally
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeAllModals();
            return;
        }
        if (e.key === 'Control' && !isCtrlPressed) {
            isCtrlPressed = true;
            updateGuardedButtonStates();
        }
        if (e.key === 'Shift' && !isShiftPressed) {
            isShiftPressed = true;
            updateGuardedButtonStates();
        }
    });
    document.addEventListener('keyup', (e) => {
        if (e.key === 'Control') {
            isCtrlPressed = false;
            updateGuardedButtonStates();
        }
        if (e.key === 'Shift') {
            isShiftPressed = false;
            updateGuardedButtonStates();
        }
    });
    window.addEventListener('blur', () => {
        isCtrlPressed = false;
        isShiftPressed = false;
        updateGuardedButtonStates();
    });

    // Start the application's data loading process
    initialize();
});


// --- View Toggling & Modals ---
function showMainView() {
    mainContainer.style.display = 'block';
    historyContainer.style.display = 'none';
    if (tubeDatabaseContainer) tubeDatabaseContainer.style.display = 'none';
    mainViewBtn.classList.add('active');
    historyViewBtn.classList.remove('active');
    if (databaseViewBtn) databaseViewBtn.classList.remove('active');
    renderUI();
}
async function showHistoryView() {
    mainContainer.style.display = 'none';
    historyContainer.style.display = 'block';
    if (tubeDatabaseContainer) tubeDatabaseContainer.style.display = 'none';
    mainViewBtn.classList.remove('active');
    historyViewBtn.classList.add('active');
    if (databaseViewBtn) databaseViewBtn.classList.remove('active');
    
    historyList.innerHTML = '<p>Loading history...</p>';
    try {
        const historyData = await window.pywebview.api.get_history();
        renderHistory(historyData);
    } catch (e) {
        console.error("Failed to load history:", e);
        historyList.innerHTML = '<p style="color: red;">Error loading history.</p>';
    }
}
async function showTubeDatabaseView() {
    mainContainer.style.display = 'none';
    historyContainer.style.display = 'none';
    if (tubeDatabaseContainer) tubeDatabaseContainer.style.display = 'block';
    mainViewBtn.classList.remove('active');
    historyViewBtn.classList.remove('active');
    if (databaseViewBtn) databaseViewBtn.classList.add('active');
    await loadTubeDatabase();
}
async function openSummaryModal() {
    summaryModal.style.display = 'flex';
    await updateSummaryPreview();
}
function closeSummaryModal() {
    summaryModal.style.display = 'none';
}

function closeDebugModal() {
    if (debugModal) debugModal.style.display = 'none';
}
function openSearchModal(text) {
    if (!searchModal) return;
    if (searchResult) searchResult.textContent = text || '';
    searchModal.style.display = 'flex';
}
function closeSearchModal() {
    if (searchModal) searchModal.style.display = 'none';
}
function closeAllModals() {
    closeSearchModal();
    closeDebugModal();
    closeSummaryModal();
    closeTubeDatabaseModal();
    closeInventoryUseModal();
    closeSettingsModal();
    closeInventoryExportModal();
    closeOrderPriorityModal();
}

async function openSettingsModal() {
    try {
        const response = await window.pywebview.api.get_config_settings();
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Impossibile caricare le impostazioni.');
            return;
        }
        const config = response.config || {};
        applyLockColors(config.lock_unlocked_color, config.lock_locked_color);
        Object.entries(settingsPathFieldIds).forEach(([configKey, elementId]) => {
            const field = document.getElementById(elementId);
            if (field) field.value = config[configKey] || '';
        });
        document.getElementById('settings-lock-unlocked-color').value = lockColors.unlocked;
        document.getElementById('settings-lock-locked-color').value = lockColors.locked;
        document.getElementById('settings-inventory-request-enabled').checked = !!config.inventory_request_enabled;
        document.getElementById('settings-order-low-quantity').value = parseNonNegativeInteger(config.order_priority_low_quantity, 1);
        document.getElementById('settings-order-medium-quantity').value = parseNonNegativeInteger(config.order_priority_medium_quantity, 3);
        document.getElementById('settings-order-high-quantity').value = parseNonNegativeInteger(config.order_priority_high_quantity, 5);
        document.getElementById('settings-nesting-gap-mm').value = Number.isFinite(Number(config.nesting_gap_mm)) ? Number(config.nesting_gap_mm) : 2;
        document.getElementById('settings-nesting-rod-tolerance-mm').value =
            Number.isFinite(Number(config.nesting_rod_tolerance_mm))
                ? Math.max(0, Math.min(50, Number(config.nesting_rod_tolerance_mm))) : 1;
        document.getElementById('settings-nesting-tail-reserve-max-length-mm').value =
            Number.isFinite(Number(config.nesting_tail_reserve_max_length_mm))
                ? Math.max(0, Math.min(6000, Number(config.nesting_tail_reserve_max_length_mm))) : 5000;
        document.getElementById('settings-nesting-rotation-visualization-enabled').checked = !!config.nesting_rotation_visualization_enabled;
        document.getElementById('settings-nesting-debug-enabled').checked = config.nesting_debug_enabled !== false;
        document.getElementById('settings-nested-text-marking-enabled').checked = !!config.nested_text_marking_enabled;
        document.getElementById('settings-round-text-head-motion-enabled').checked = config.nested_round_text_head_motion_enabled !== false;
        document.getElementById('settings-nested-text-marking-height-mm').value = Number.isFinite(Number(config.nested_text_marking_height_mm))
            ? Math.min(10, Math.max(1, Number(config.nested_text_marking_height_mm)))
            : 5;
        document.getElementById('settings-nested-text-marking-min-height-mm').value =
            Number.isFinite(Number(config.nested_text_marking_min_height_mm))
                ? Math.min(10, Math.max(0.5, Number(config.nested_text_marking_min_height_mm))) : 2;
        const roundTipMode = ['short', 'long', 'both', 'none'].includes(String(config.nested_round_tip_marking_mode || '').toLowerCase())
            ? String(config.nested_round_tip_marking_mode).toLowerCase()
            : (config.nested_round_tip_marking_enabled !== false ? 'short' : 'none');
        document.getElementById('settings-round-tip-marking-mode').value = roundTipMode;
        document.getElementById('settings-round-tip-marking-length-mm').value = Number.isFinite(Number(config.nested_round_tip_marking_length_mm))
            ? Math.min(100, Math.max(1, Number(config.nested_round_tip_marking_length_mm)))
            : 20;
        document.getElementById('settings-order-include-low-priority').checked = config.order_include_low_priority !== false;
        document.getElementById('settings-igs-hide-quantity-mismatches').checked = !!config.igs_hide_quantity_mismatch_warnings;
        settingsIgnoredFolders = Array.isArray(config.ignore_folders) ? [...config.ignore_folders] : [];
        settingsIgnoreInput.value = '';
        renderIgnoredFolders();
        setSettingsCategory('paths');
        document.body.classList.add('modal-scroll-locked');
        settingsModal.style.display = 'flex';
    } catch (error) {
        console.error(error);
        alert('Impossibile caricare le impostazioni.');
    }
}

function setSettingsCategory(category) {
    if (!settingsModal) return;
    const requested = String(category || 'paths');
    settingsModal.querySelectorAll('[data-settings-category]').forEach(button => {
        button.classList.toggle('active', button.dataset.settingsCategory === requested);
    });
    settingsModal.querySelectorAll('[data-settings-panel]').forEach(panel => {
        panel.classList.toggle('active', panel.dataset.settingsPanel === requested);
    });
}

function applyLockColors(unlocked, locked) {
    const validColor = value => /^#[0-9a-fA-F]{6}$/.test(String(value || ''));
    lockColors = {
        unlocked: validColor(unlocked) ? String(unlocked) : '#dc3545',
        locked: validColor(locked) ? String(locked) : '#198754',
    };
    document.documentElement.style.setProperty('--lock-unlocked-color', lockColors.unlocked);
    document.documentElement.style.setProperty('--lock-locked-color', lockColors.locked);
}

function closeSettingsModal() {
    if (settingsModal) settingsModal.style.display = 'none';
    document.body.classList.remove('modal-scroll-locked');
}

function renderIgnoredFolders() {
    if (!settingsIgnoreList) return;
    settingsIgnoreList.innerHTML = '';
    if (settingsIgnoredFolders.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'settings-ignore-empty';
        empty.textContent = 'Nessuna cartella ignorata';
        settingsIgnoreList.appendChild(empty);
        return;
    }
    settingsIgnoredFolders.forEach((folder, index) => {
        const item = document.createElement('div');
        item.className = 'settings-ignore-item';
        const label = document.createElement('span');
        label.textContent = folder;
        const removeButton = document.createElement('button');
        removeButton.type = 'button';
        removeButton.className = 'settings-ignore-remove';
        removeButton.dataset.ignoreIndex = String(index);
        removeButton.title = 'Rimuovi cartella ignorata';
        removeButton.textContent = '\u00d7';
        item.append(label, removeButton);
        settingsIgnoreList.appendChild(item);
    });
}

function addIgnoredFolderFromInput() {
    const folder = (settingsIgnoreInput?.value || '').trim();
    if (!folder) return;
    if (!settingsIgnoredFolders.some(item => item.toLowerCase() === folder.toLowerCase())) {
        settingsIgnoredFolders.push(folder);
        renderIgnoredFolders();
    }
    settingsIgnoreInput.value = '';
    settingsIgnoreInput.focus();
}

function handleIgnoredFolderClick(event) {
    const removeButton = event.target.closest('[data-ignore-index]');
    if (!removeButton) return;
    const index = parseInt(removeButton.dataset.ignoreIndex, 10);
    if (Number.isInteger(index) && index >= 0 && index < settingsIgnoredFolders.length) {
        settingsIgnoredFolders.splice(index, 1);
        renderIgnoredFolders();
    }
}

async function pickSettingsPath(button) {
    try {
        let response;
        if (button.dataset.pickerType === 'excel') {
            response = await window.pywebview.api.pick_inventory_excel_file();
        } else if (button.dataset.pickerType === 'json') {
            response = await window.pywebview.api.pick_code_catalog_file();
        } else {
            response = await window.pywebview.api.pick_settings_folder();
        }
        if (response?.status === 'success' && response.path) {
            const target = document.getElementById(button.dataset.settingsPicker);
            if (target) target.value = response.path;
            if (button.dataset.settingsPicker === 'settings-inventory-request-folder') {
                const setupResponse = await window.pywebview.api.initialize_inventory_request_folder(response.path);
                if (!setupResponse || setupResponse.status !== 'success') {
                    alert(setupResponse?.message || 'Impossibile preparare la cartella condivisa.');
                }
            }
        }
    } catch (error) {
        console.error(error);
        alert('Impossibile aprire la selezione del percorso.');
    }
}

async function saveSettings() {
    try {
        const payload = {
            ignore_folders: settingsIgnoredFolders,
            inventory_request_enabled: document.getElementById('settings-inventory-request-enabled').checked,
            lock_unlocked_color: document.getElementById('settings-lock-unlocked-color').value,
            lock_locked_color: document.getElementById('settings-lock-locked-color').value,
            order_priority_low_quantity: parseNonNegativeInteger(document.getElementById('settings-order-low-quantity').value, 1),
            order_priority_medium_quantity: parseNonNegativeInteger(document.getElementById('settings-order-medium-quantity').value, 3),
            order_priority_high_quantity: parseNonNegativeInteger(document.getElementById('settings-order-high-quantity').value, 5),
            order_include_low_priority: document.getElementById('settings-order-include-low-priority').checked,
            nesting_gap_mm: Math.max(0, Number(document.getElementById('settings-nesting-gap-mm').value) || 0),
            nesting_rod_tolerance_mm: Math.max(0, Math.min(50,
                Number(document.getElementById('settings-nesting-rod-tolerance-mm').value) || 0)),
            nesting_tail_reserve_max_length_mm: Math.max(0, Math.min(6000,
                Number(document.getElementById('settings-nesting-tail-reserve-max-length-mm').value) || 0)),
            nesting_algorithm: 'current',
            nesting_rotation_visualization_enabled: document.getElementById('settings-nesting-rotation-visualization-enabled').checked,
            nesting_debug_enabled: document.getElementById('settings-nesting-debug-enabled').checked,
            igs_hide_quantity_mismatch_warnings: document.getElementById('settings-igs-hide-quantity-mismatches').checked,
            nested_text_marking_enabled: document.getElementById('settings-nested-text-marking-enabled').checked,
            nested_round_text_head_motion_enabled: document.getElementById('settings-round-text-head-motion-enabled').checked,
            nested_text_marking_min_height_mm: Math.min(10, Math.max(0.5,
                Number(document.getElementById('settings-nested-text-marking-min-height-mm').value) || 2)),
            nested_text_marking_height_mm: Math.min(
                10,
                Math.max(
                    1,
                    Number(document.getElementById('settings-nested-text-marking-height-mm').value) || 5
                )
            ),
            nested_round_tip_marking_mode: document.getElementById('settings-round-tip-marking-mode').value,
            nested_round_tip_marking_enabled: document.getElementById('settings-round-tip-marking-mode').value !== 'none',
            nested_round_tip_marking_length_mm: Math.min(
                100,
                Math.max(
                    1,
                    Number(document.getElementById('settings-round-tip-marking-length-mm').value) || 20
                )
            ),
        };
        Object.entries(settingsPathFieldIds).forEach(([configKey, elementId]) => {
            payload[configKey] = document.getElementById(elementId)?.value || '';
        });
        const response = await window.pywebview.api.save_config_settings(payload);
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Impossibile salvare le impostazioni.');
            return;
        }
        closeSettingsModal();
        lockedRodExportSettingsSignature = exportSettingsSignature(response.config || payload);
        applyLockColors(response.config?.lock_unlocked_color, response.config?.lock_locked_color);
        nestingRodToleranceMm = Number(response.config?.nesting_rod_tolerance_mm ?? 1);
        nestingSettingsKey = `gap:${Number(response.config?.nesting_gap_mm ?? payload.nesting_gap_mm ?? 2)}|tolerance:${nestingRodToleranceMm}|algorithm:current|full-rod-v3`;
        nestingRotationVisualizationEnabled = !!response.config?.nesting_rotation_visualization_enabled;
        nestingDebugEnabled = response.config?.nesting_debug_enabled !== false;
        hideQuantityOnlyIgsWarnings = !!response.config?.igs_hide_quantity_mismatch_warnings;
        invalidateNestingCache();
        document.getElementById('current-folder-path').textContent = response.config?.da_fare_path || 'Non impostato';
        await loadTubeData();
        if (tubeDatabaseContainer?.style.display !== 'none') await loadTubeDatabase();
    } catch (error) {
        console.error(error);
        alert('Impossibile salvare le impostazioni.');
    }
}

function openInventoryExportModal() {
    if (!inventoryExportModal) return;
    inventoryExportIncludeMissing.checked = true;
    inventoryExportModal.style.display = 'flex';
}

function closeInventoryExportModal() {
    if (inventoryExportModal) inventoryExportModal.style.display = 'none';
}

async function generateTubeInventoryXlsx() {
    try {
        const response = await window.pywebview.api.generate_tube_inventory_xlsx(inventoryExportIncludeMissing.checked);
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Errore durante la generazione dell\'inventario Excel.');
            return;
        }
        closeInventoryExportModal();
        alert(`Inventario Excel generato:\n${response.path}\n\nTubi tondi: ${response.round_count}\nTubi quadri/rettangolari: ${response.shaped_count}`);
    } catch (error) {
        console.error(error);
        alert('Errore durante la generazione dell\'inventario Excel.');
    }
}

async function runInventorySearch() {
    const dim = (searchDimInput?.value || '').trim();
    const sp = (searchSpInput?.value || '').trim();
    const mat = (searchMatSelect?.value || '304').trim();
    const fin = (searchFinSelect?.value || '2B').trim();

    if (!dim || !sp) {
        alert("Inserisci Dimensione e Spessore.");
        return;
    }

    try {
        const resp = await window.pywebview.api.search_tube_inventory(dim, sp, mat, fin);
        if (resp && resp.text) {
            openSearchModal(resp.text);
        } else if (resp && resp.message) {
            alert(resp.message);
        } else {
            alert("Errore durante la ricerca in inventario.");
        }
    } catch (err) {
        console.error(err);
        alert("Errore durante la ricerca in inventario.");
    }
}

async function showDebugModal() {
    const debugModal = document.getElementById('debug-modal');
    const debugArea = document.getElementById('debug-info-area');
    debugArea.textContent = 'Loading debug info...';
    debugModal.style.display = 'flex';
    
    const info = await window.pywebview.api.get_debug_info();
    
    let infoText = `Percorso Dati Applicazione:\n${info.app_data_path}\n\n`;
    infoText += `Percorso File di Configurazione:\n${info.config_file_path}\n\n`;
    infoText += `Contenuto Configurazione Caricato:\n${JSON.stringify(info.loaded_config_content, null, 2)}\n\n`;
    infoText += `Percorso 'DA FARE' in uso:\n${info.da_fare_path_in_use || 'Non impostato'}\n\n`;
    infoText += `Database Tubi:\n${JSON.stringify(info.inventory_debug?.database || {}, null, 2)}`;
    
    debugArea.textContent = infoText;
}


// --- Summary Logic ---
async function updateSummaryPreview() {
    const threshold = parseInt(thresholdSlider.value, 10);
    thresholdValue.textContent = `${threshold}%`;
    summaryPreview.textContent = 'Generazione riepilogo in corso...';
    try {
        const plan = await buildSummaryPlanFromCurrentView();
        const summaryData = await window.pywebview.api.get_summary_data_for_plan(threshold, plan);
        summaryPreview.textContent = summaryData.text;
    } catch (e) {
        console.error("Failed to generate summary:", e);
        summaryPreview.textContent = "Errore durante la generazione del riepilogo.";
    }
}
function handleSliderChange() {
    updateSummaryPreview();
}
async function generateSummaryFile() {
    const summaryText = summaryPreview.textContent;
    if (!summaryText || summaryText.includes('in corso') || summaryText.includes('Errore')) {
        alert("Nessun riepilogo valido da generare.");
        return;
    }
    try {
        const response = await window.pywebview.api.save_and_open_summary(summaryText);
        if (response.status === 'success') {
            alert(`File di riepilogo salvato con successo:\n${response.path}`);
            closeSummaryModal();
        } else {
            alert(`Errore durante la generazione del file:\n${response.message}`);
        }
    } catch(e) {
        console.error("Failed to save summary file:", e);
        alert("Un errore critico ha impedito il salvataggio del file.");
    }
}


// --- Initialization & Data Loading ---
async function initialize() {
    try {
        const savedState = await window.pywebview.api.load_ui_state() || {};
        daFareOverrides = savedState.daFareOverrides || {};
        uiPreferences = savedState.uiPreferences || { sorting: {}, columnWidths: {} };
        uiPreferences.sorting = uiPreferences.sorting || {};
        uiPreferences.tubeGroupSort = uiPreferences.tubeGroupSort || 'name-asc';
        uiPreferences.columnWidths = uiPreferences.columnWidths || {};
        uiPreferences.databaseCollapsedRipiani = uiPreferences.databaseCollapsedRipiani || {};
        uiPreferences.databaseCollapsedLocations = uiPreferences.databaseCollapsedLocations || {};
        uiPreferences.showUnlockedRodsDefault = uiPreferences.showUnlockedRodsDefault !== false;
        uiPreferences.showUnlockedRodsByTube = uiPreferences.showUnlockedRodsByTube || {};
        dbCollapsedRipiani = uiPreferences.databaseCollapsedRipiani;
        dbCollapsedLocations = uiPreferences.databaseCollapsedLocations;
        lockedRods = sanitizeLockedRods(savedState.lockedRods || {});
        restoreNestingResultCache(savedState.nestingResultCache || {});

        // Main nesting groups always start collapsed. Cached rods are retained
        // across restarts but no optimizer work runs until a group is opened.
        expandedState = {};

        const configResponse = await window.pywebview.api.get_config_settings();
        if (configResponse?.status === 'success') {
            lockedRodExportSettingsSignature = exportSettingsSignature(configResponse.config || {});
            applyLockColors(configResponse.config?.lock_unlocked_color, configResponse.config?.lock_locked_color);
            nestingRodToleranceMm = Number(configResponse.config?.nesting_rod_tolerance_mm ?? 1);
            nestingSettingsKey = `gap:${Number(configResponse.config?.nesting_gap_mm ?? 2)}|tolerance:${nestingRodToleranceMm}|algorithm:current|full-rod-v3`;
            nestingRotationVisualizationEnabled = !!configResponse.config?.nesting_rotation_visualization_enabled;
            nestingDebugEnabled = configResponse.config?.nesting_debug_enabled !== false;
            hideQuantityOnlyIgsWarnings = !!configResponse.config?.igs_hide_quantity_mismatch_warnings;
        }
        
        const initialData = await window.pywebview.api.get_initial_data();
        
        if (initialData && initialData.da_fare_path) {
            document.getElementById('current-folder-path').textContent = initialData.da_fare_path;
            await loadTubeData();
        } else {
            document.getElementById('current-folder-path').textContent = 'Non impostato';
            mainContainer.innerHTML = `
                <div class="error-message" style="text-align: center; padding: 40px;">
                    <h2>Benvenuto!</h2>
                    <p>La cartella di lavoro non è stata ancora impostata.</p>
                    <p>Per favore, seleziona la tua cartella 'Tubi' principale.</p>
                    <button id="select-folder-initial-btn" class="action-button" style="padding: 10px 20px; font-size: 1.1em; margin-top: 20px;">Seleziona Cartella</button>
                </div>`;
            document.getElementById('select-folder-initial-btn').addEventListener('click', selectFolderAndReload);
        }
    } catch (e) {
        console.error("Initialization failed:", e);
        alert("A critical error occurred on startup. Check the browser console for details.");
    }
}
async function convertIgsFileToZzx(sourceMode = 'files') {
    const folderMode = sourceMode === 'folder';
    const button = document.getElementById(
        folderMode ? 'igs-folder-to-zzx-btn' : 'igs-to-zzx-btn'
    );
    if (!button || button.disabled) return;

    const originalText = button.textContent;
    button.disabled = true;

    const fileNameFromPath = filePath => {
        const normalized = String(filePath || '').replace(/\\/g, '/');
        return normalized.split('/').pop() || normalized;
    };

    const runBatch = async (paths, overwrite) => {
        button.textContent = paths.length === 1
            ? 'Conversione...'
            : `Conversione ${paths.length} IGS...`;

        try {
            const response = await window.pywebview.api.convert_selected_igs_files_to_zzx(
                paths,
                overwrite
            );
            if (!response || response.status !== 'success') {
                throw new Error(
                    response?.message || 'Conversione batch IGS -> ZZX non riuscita.'
                );
            }
            return response;
        } catch (error) {
            console.error('IGS -> ZZX batch conversion failed:', error);
            return {
                status: 'error',
                message: error?.message || 'Errore durante la conversione IGS -> ZZX.',
                results: []
            };
        }
    };

    try {
        let picked;
        if (folderMode) {
            button.textContent = 'Seleziona cartella...';
            const folder = await window.pywebview.api.pick_igs_folder();
            if (!folder || folder.status === 'cancelled') return;
            if (folder.status !== 'success' || !folder.path) {
                throw new Error(
                    folder?.message || 'Impossibile selezionare la cartella.'
                );
            }

            button.textContent = 'Scansione cartella...';
            picked = await window.pywebview.api.find_igs_files_in_folder(
                folder.path
            );
            if (!picked || picked.status !== 'success') {
                throw new Error(
                    picked?.message || 'Errore durante la scansione della cartella.'
                );
            }
            if (!Array.isArray(picked.paths) || picked.paths.length === 0) {
                alert(
                    'Nessun file IGS/IGES trovato nella cartella selezionata o nelle sue sottocartelle.'
                );
                return;
            }
        } else {
            button.textContent = 'Seleziona IGS...';
            picked = await window.pywebview.api.pick_igs_files();
            if (!picked || picked.status === 'cancelled') return;
        }

        const paths = Array.from(new Set(
            Array.isArray(picked.paths)
                ? picked.paths.filter(Boolean)
                : (picked.path ? [picked.path] : [])
        ));

        if (picked.status !== 'success' || paths.length === 0) {
            throw new Error(
                picked?.message || 'Impossibile selezionare i file IGS.'
            );
        }

        const successful = [];
        const existing = [];
        const failed = [];
        let totalElapsedSeconds = 0;
        let workersUsed = 0;

        const firstBatch = await runBatch(paths, false);
        if (firstBatch.status !== 'success') {
            throw new Error(
                firstBatch.message || 'Conversione batch IGS -> ZZX non riuscita.'
            );
        }

        totalElapsedSeconds += Number(firstBatch.elapsedSeconds) || 0;
        workersUsed = Math.max(
            workersUsed,
            Number(firstBatch.workersUsed) || 0
        );

        const firstResults = Array.isArray(firstBatch.results)
            ? firstBatch.results
            : [];

        paths.forEach((filePath, index) => {
            const result = firstResults[index] || {
                status: 'error',
                message: 'Nessun risultato restituito dal convertitore.'
            };

            if (result.status === 'success') {
                successful.push({ filePath, result });
            } else if (result.status === 'exists') {
                existing.push(filePath);
            } else {
                failed.push({
                    filePath,
                    message: result.message || 'Conversione non riuscita.'
                });
            }
        });

        let skippedExisting = existing.length;

        if (existing.length > 0) {
            const overwrite = confirm(
                `${existing.length} file ZZX esistono già.\n\n`
                + 'Vuoi sovrascriverli tutti e riconvertire i relativi IGS?'
            );

            if (overwrite) {
                skippedExisting = 0;
                const overwriteBatch = await runBatch(existing, true);
                if (overwriteBatch.status !== 'success') {
                    throw new Error(
                        overwriteBatch.message
                        || 'Riconversione batch IGS -> ZZX non riuscita.'
                    );
                }

                totalElapsedSeconds += Number(overwriteBatch.elapsedSeconds) || 0;
                workersUsed = Math.max(
                    workersUsed,
                    Number(overwriteBatch.workersUsed) || 0
                );

                const overwriteResults = Array.isArray(overwriteBatch.results)
                    ? overwriteBatch.results
                    : [];

                existing.forEach((filePath, index) => {
                    const result = overwriteResults[index] || {
                        status: 'error',
                        message: 'Nessun risultato restituito dal convertitore.'
                    };

                    if (result.status === 'success') {
                        successful.push({ filePath, result });
                    } else {
                        failed.push({
                            filePath,
                            message: result.message || 'Conversione non riuscita.'
                        });
                    }
                });
            }
        }

        const summaryLines = [
            folderMode
                ? 'Conversione cartella IGS completata.'
                : 'Conversione IGS completata.',
            '',
            folderMode
                ? `IGS trovati nella cartella: ${paths.length}`
                : `Selezionati: ${paths.length}`,
            `Convertiti: ${successful.length}`,
            `Già esistenti non sovrascritti: ${skippedExisting}`,
            `Errori: ${failed.length}`
        ];

        if (workersUsed > 1) {
            summaryLines.push(
                `Conversione parallela: ${workersUsed} processi`
            );
        }

        if (totalElapsedSeconds > 0) {
            summaryLines.push(
                `Tempo totale: ${totalElapsedSeconds.toFixed(1)} s`
            );
        }

        if (failed.length > 0) {
            summaryLines.push('', 'File con problemi:');
            const shownFailures = failed.slice(0, 30);
            shownFailures.forEach(item => {
                summaryLines.push(
                    `- ${fileNameFromPath(item.filePath)}\n  ${item.message}`
                );
            });
            if (failed.length > shownFailures.length) {
                summaryLines.push(
                    `...e altri ${failed.length - shownFailures.length} errori.`
                );
            }

            console.group('IGS -> ZZX: file con errori');
            failed.forEach(item => {
                console.error(item.filePath, item.message);
            });
            console.groupEnd();
        }

        if (
            paths.length === 1
            && successful.length === 1
            && failed.length === 0
        ) {
            const result = successful[0].result;
            const profile = result.profileKind || '?';
            const width = Number(result.outsideWidthMm);
            const height = Number(result.outsideHeightMm);
            const thickness = Number(result.thicknessMm);
            const length = Number(result.lengthMm);
            const dimensions = (
                Number.isFinite(width) && Number.isFinite(height)
                    ? width.toFixed(2) + ' x ' + height.toFixed(2)
                    : '?'
            );

            alert(
                'Conversione completata.\n\n'
                + 'Profilo: ' + profile + '\n'
                + 'Dimensioni: ' + dimensions + ' mm\n'
                + 'Spessore: ' + (Number.isFinite(thickness) ? thickness.toFixed(2) : '?') + ' mm\n'
                + 'Lunghezza: ' + (Number.isFinite(length) ? length.toFixed(2) : '?') + ' mm\n'
                + 'Lavorazioni interne: ' + (result.internalOperationCount ?? 0) + '\n'
                + 'Linee visualizzazione tubo: ' + (result.displayShapeCount ?? 0) + '\n'
                + 'Tempo: ' + ((Number(result.elapsedSeconds) || totalElapsedSeconds || 0).toFixed(1)) + ' s\n\n'
                + 'ZZX: ' + result.outputPath
            );
        } else {
            alert(summaryLines.join('\n'));
        }

        if (successful.length > 0) {
            await loadTubeData();
        }
    } catch (error) {
        console.error('IGS -> ZZX batch conversion failed:', error);
        alert(error?.message || 'Errore durante la conversione IGS -> ZZX.');
    } finally {
        button.disabled = false;
        button.textContent = originalText;
    }
}

async function loadTubeData() {
    console.log("Requesting fresh tube data from Python...");
    mainContainer.innerHTML = '<p>Loading...</p>';
    try {
        const data = await window.pywebview.api.get_tubes_state();
        if (data === null || typeof data === 'undefined') {
            throw new Error("Received null or undefined data from backend. Check the Python console for a traceback.");
        }
        allTubeData = data;
        const nestingCacheChanged = pruneNestingCacheAgainstCurrentData();
        unmatchedIgsFiles = await window.pywebview.api.get_unmatched_igs_files();
        zzxValidationIssues = await window.pywebview.api.get_zzx_validation_issues();
        console.log("Received fresh data from backend:", allTubeData);
        await renderUI();
        if (nestingCacheChanged) {
            await saveUiState();
        }
        showIgsWarningAlertIfNeeded();
        showZzxWarningAlertIfNeeded();
    } catch (e) {
        console.error("Error fetching tube data:", e);
        mainContainer.innerHTML = `<p style="color: red;">Error loading data. Check the terminal for a detailed error message.</p>`;
    }
}
function getTubeDatabaseFilters() {
    return {
        misura: (dbFilterMisura?.value || '').trim(),
        spessore: (dbFilterSpessore?.value || '').trim(),
        forma: dbFilterForma?.value || 'tutti',
        materiale: dbFilterMateriale?.value || 'tutti',
        finitura: dbFilterFinitura?.value || 'tutti',
        codice: dbFilterCodice?.value || 'tutti'
    };
}
async function loadTubeDatabase() {
    if (!tubeDatabaseList) return;
    tubeDatabaseStatus.textContent = 'Caricamento Database Tubi...';
    tubeDatabaseList.innerHTML = '';
    try {
        const resp = await window.pywebview.api.get_tube_database(getTubeDatabaseFilters());
        if (!resp || resp.status !== 'success') {
            tubeDatabaseStatus.textContent = resp?.message || 'Database Tubi non disponibile.';
            return;
        }
        tubeDatabaseRows = resp.rows || [];
        tubeDatabaseLocations = resp.locations || [];
        tubeDatabaseTargets = resp.targets || [];
        tubeDatabaseDebug = resp.debug || {};
        renderTubeDatabase(tubeDatabaseDebug);
    } catch (e) {
        console.error(e);
        tubeDatabaseStatus.textContent = 'Errore durante il caricamento del Database Tubi.';
    }
}
function updateTubeOrderSelectionToolbar() {
    const visible = tubeDatabaseRows.map(row => row.key).filter(Boolean);
    const allSelected = visible.length > 0 &&
        visible.every(key => dbOrderSelected.has(key));
    const anySelected = visible.some(key => dbOrderSelected.has(key));
    const toggle = document.getElementById('db-order-select-visible');
    if (toggle) {
        toggle.checked = allSelected;
        toggle.indeterminate = anySelected && !allSelected;
        toggle.disabled = visible.length === 0;
    }
    const status = document.getElementById('db-order-selection-status');
    if (status) {
        const manuallyOrdered = tubeDatabaseRows.filter(row => row.manualOrder).length;
        status.textContent = dbOrderSelected.size + ' selezionati · ' +
            manuallyOrdered + ' già in ordine (tra i visibili)';
    }
    for (const id of ['db-order-add-selected', 'db-order-remove-selected']) {
        const button = document.getElementById(id);
        if (button) button.disabled = dbOrderSelected.size === 0;
    }
}

function selectVisibleTubeOrders(event) {
    const checked = !!event.target.checked;
    tubeDatabaseRows.forEach(row => {
        if (!row.key) return;
        if (checked) dbOrderSelected.add(row.key);
        else dbOrderSelected.delete(row.key);
    });
    renderTubeDatabase(tubeDatabaseDebug);
}

function handleTubeOrderSelectionChange(event) {
    const input = event.target.closest('input.database-order-select');
    if (!input) return;
    const key = input.dataset.orderKey;
    if (!key) return;
    if (input.checked) dbOrderSelected.add(key);
    else dbOrderSelected.delete(key);
    // One tube type may be present on several location cards. Keep every
    // checkbox in sync with its canonical identity across both views.
    renderTubeDatabase(tubeDatabaseDebug);
}

async function updateSelectedTubeOrders(operation) {
    const keys = [...dbOrderSelected];
    if (!keys.length) {
        alert('Seleziona almeno un tubo dal database.');
        return;
    }
    if (!['add', 'remove'].includes(operation)) return;
    const add = operation === 'add';
    try {
        const result = await window.pywebview.api.set_manual_tube_order({
            operation, keys
        });
        if (result?.status !== 'success') {
            throw new Error(result?.message || 'Impossibile aggiornare Ordine tubi.');
        }
        dbOrderSelected.clear();
        await loadTubeDatabase();
        alert((add ? 'Tubi aggiunti a Ordine tubi: ' :
            'Tubi rimossi da Ordine tubi: ') +
            result.changed + '. Totale selezionati manualmente: ' +
            result.selected_count + '.');
    } catch (error) {
        console.error('[TubeNest ORDER] Manual tube order failed:', error);
        alert(error?.message || 'Errore durante la modifica di Ordine tubi.');
    }
}

function orderPriorityBadge(priority) {
    const normalized = ['bassa', 'media', 'alta'].includes(String(priority || '').toLowerCase())
        ? String(priority).toLowerCase()
        : 'media';
    const label = normalized.charAt(0).toUpperCase() + normalized.slice(1);
    return `<span class="order-priority-badge priority-${normalized}">${label}</span>`;
}
function renderTubeDatabase(debug) {
    const totalTypes = tubeDatabaseRows.length;
    const totalQuantity = tubeDatabaseRows.reduce((sum, row) => sum + (parseInt(row.quantitaTotale, 10) || 0), 0);
    tubeDatabaseStatus.textContent = `${totalTypes} tipi tubo visualizzati, ${totalQuantity} verghe totali. Posizioni: ${debug.position_rows || '-'} in ${debug.locations_count || '-'} ubicazioni.`;
    updateTubeOrderSelectionToolbar();

    if (tubeDatabaseMode === 'panel') {
        renderTubeDatabasePanels();
        return;
    }

    if (tubeDatabaseRows.length === 0) {
        tubeDatabaseList.innerHTML = '<p>Nessun tubo trovato con questi filtri.</p>';
        return;
    }

    const rows = [...tubeDatabaseRows].sort(compareTubeDatabaseRows);
    const headers = [
        { key: 'select', label: 'Selez.' },
        { key: 'misura', label: 'Misura' },
        { key: 'spessore', label: 'Spessore' },
        { key: 'forma', label: 'Forma' },
        { key: 'materiale', label: 'Materiale' },
        { key: 'finitura', label: 'Finitura' },
        { key: 'codice', label: 'Codice' },
        { key: 'priorita', label: 'Priorita' },
        { key: 'quantitaTotale', label: 'Quantita' },
        { key: 'posizioni', label: 'Posizioni' },
        { key: 'actions', label: 'Azioni' }
    ];

    let html = '<div class="database-table">';
    headers.forEach(header => {
        const arrow = header.key === tubeDatabaseSort.key ? (tubeDatabaseSort.dir === 'asc' ? '▲' : '▼') : '';
        const sortAttr = ['actions', 'select'].includes(header.key)
            ? '' : ` data-db-sort="${header.key}"`;
        html += `<div class="database-header"${sortAttr}>${header.label} <span class="sort-arrow">${arrow}</span></div>`;
    });

    rows.forEach(row => {
        const positions = (row.posizioni || [])
            .sort((a, b) => String(a.label).localeCompare(String(b.label)))
            .map(pos => `${escapeHtml(pos.label)} ${pos.quantita}V`)
            .join('<br>');

        const selected = dbOrderSelected.has(row.key) ? ' checked' : '';
        const selectedLabel = row.manualOrder
            ? '<span class="database-in-manual-order" title="Selezionato manualmente per Ordine tubi">In ordine' +
                (row.orderedQuantity ? ' · ' + escapeHtml(row.orderedQuantity) + 'V richieste' : '') +
              '</span>'
            : '';
        html += `<div class="database-cell database-selection-cell">
                    <input type="checkbox" class="database-order-select" data-order-key="${escapeAttr(row.key)}"
                        aria-label="Seleziona ${escapeAttr(row.misura)} per Ordine tubi"${selected}>
                 </div>
                 <div class="database-cell"><strong>${escapeHtml(row.misura)}</strong>${selectedLabel}</div>
                 <div class="database-cell">${escapeHtml(formatNumber(row.spessore))}</div>
                 <div class="database-cell">${escapeHtml(row.forma)}</div>
                 <div class="database-cell">${escapeHtml(row.materiale)}</div>
                 <div class="database-cell">${escapeHtml(row.finitura)}</div>
                 <div class="database-cell database-code ${row.hasCode ? '' : 'missing-code'}">${escapeHtml(row.codice || 'CODICE MANCANTE')}</div>
                 <div class="database-cell">${row.hasCode ? orderPriorityBadge(row.priorita) : '-'}</div>
                 <div class="database-cell database-qty">${escapeHtml(row.quantitaTotale)}</div>
                 <div class="database-cell database-positions">${positions}</div>
                 <div class="database-cell">
                    <button class="action-button database-mini-button" data-db-action="edit-code"
                        data-misura="${escapeAttr(row.misura)}"
                        data-spessore="${escapeAttr(formatNumber(row.spessore))}"
                        data-materiale="${escapeAttr(row.materiale)}"
                        data-finitura="${escapeAttr(row.finitura)}"
                        data-codice="${escapeAttr(row.codice || '')}">Codice</button>
                 </div>`;
    });
    html += '</div>';
    tubeDatabaseList.innerHTML = html;
    updateGuardedButtonStates();
}
function setTubeDatabaseMode(mode) {
    tubeDatabaseMode = mode;
    if (dbListViewBtn) dbListViewBtn.classList.toggle('active', mode === 'list');
    if (dbPanelViewBtn) dbPanelViewBtn.classList.toggle('active', mode === 'panel');
    renderTubeDatabase(tubeDatabaseDebug);
}
function databaseRipianoKey(locationName, ripianoName) {
    return `${locationName || ''}::${ripianoName || ''}`;
}
function renderTubeDatabasePanels() {
    if (!tubeDatabaseLocations || tubeDatabaseLocations.length === 0) {
        tubeDatabaseList.innerHTML = '<p>Nessuna scaffalatura trovata con questi filtri.</p>';
        return;
    }

    let html = '<div class="database-panels">';
    tubeDatabaseLocations.forEach(location => {
        const locationQty = (location.ripiani || []).reduce((sum, ripiano) => {
            return sum + (ripiano.tubi || []).reduce((inner, tube) => inner + (parseInt(tube.quantita, 10) || 0), 0);
        }, 0);
        const locationCollapsed = !!dbCollapsedLocations[location.name];

        html += `<section class="database-location-panel${locationCollapsed ? ' collapsed' : ''}">
                    <div class="database-location-header">
                        <button class="database-ripiano-toggle" data-db-action="toggle-location" data-location="${escapeAttr(location.name)}" title="${locationCollapsed ? 'Espandi scaffalatura' : 'Comprimi scaffalatura'}">${locationCollapsed ? '&#9654;' : '&#9660;'}</button>
                        <h3>${escapeHtml(location.name)}</h3>
                        <span>${locationQty}V</span>
                        <button class="action-button database-mini-button" data-db-action="add-ripiano" data-location="${escapeAttr(location.name)}">+ Ripiano</button>
                        ${location.type === 'terra' ? '' : `<button class="action-button database-mini-button remove-btn ctrl-shift-required" data-db-action="remove-scaffolding" data-location="${escapeAttr(location.name)}">Rimuovi</button>`}
                    </div>`;

        if (locationCollapsed) {
            html += '</section>';
            return;
        }

        html += '<div class="database-ripiani-grid">';

        (location.ripiani || []).forEach(ripiano => {
            const ripianoQty = (ripiano.tubi || []).reduce((sum, tube) => sum + (parseInt(tube.quantita, 10) || 0), 0);
            const collapseKey = databaseRipianoKey(location.name, ripiano.name);
            const isCollapsed = !!dbCollapsedRipiani[collapseKey];
            html += `<div class="database-ripiano${isCollapsed ? ' collapsed' : ''}">
                        <div class="database-ripiano-header">
                            <button class="database-ripiano-toggle" data-db-action="toggle-ripiano" data-collapse-key="${escapeAttr(collapseKey)}" title="${isCollapsed ? 'Espandi ripiano' : 'Comprimi ripiano'}">${isCollapsed ? '▶' : '▼'}</button>
                            <strong>${escapeHtml(ripiano.name)}</strong>
                            <span>${ripianoQty}V</span>
                            <button class="action-button database-mini-button" data-db-action="add-here" data-location="${escapeAttr(location.name)}" data-ripiano="${escapeAttr(ripiano.name)}">Aggiungi qui</button>
                            <button class="action-button database-mini-button remove-btn ctrl-shift-required" data-db-action="remove-ripiano" data-location="${escapeAttr(location.name)}" data-ripiano="${escapeAttr(ripiano.name)}">Rimuovi</button>
                        </div>`;

            if (isCollapsed) {
                html += '';
            } else if (!ripiano.tubi || ripiano.tubi.length === 0) {
                html += '<div class="database-empty-ripiano">Vuoto</div>';
            } else {
                html += '<div class="database-tube-cards">';
                ripiano.tubi.forEach(tube => {
                    const selected = dbOrderSelected.has(tube.key) ? ' checked' : '';
                    html += `<div class="database-tube-card"
                                data-location="${escapeAttr(location.name)}"
                                data-ripiano="${escapeAttr(ripiano.name)}"
                                data-misura="${escapeAttr(tube.misura)}"
                                data-spessore="${escapeAttr(formatNumber(tube.spessore))}"
                                data-materiale="${escapeAttr(tube.materiale)}"
                                data-finitura="${escapeAttr(tube.finitura)}"
                                data-quantita="${escapeAttr(tube.quantita)}"
                                data-codice="${escapeAttr(tube.codice || '')}"
                                data-priorita="${escapeAttr(tube.priorita || '')}">
                                <label class="database-order-card-choice">
                                    <input type="checkbox" class="database-order-select"
                                        data-order-key="${escapeAttr(tube.key)}" aria-label="Seleziona tubo per Ordine tubi"${selected}>
                                    Seleziona per ordine
                                    ${tube.manualOrder ? '<span class="database-in-manual-order">In ordine' +
                                        (tube.orderedQuantity ? ' · ' + escapeHtml(tube.orderedQuantity) + 'V richieste' : '') +
                                        '</span>' : ''}
                                </label>
                                <div class="database-tube-main">${escapeHtml(tube.misura)} x ${escapeHtml(formatNumber(tube.spessore))}</div>
                                <div class="database-tube-meta">${escapeHtml(tube.materiale)} ${escapeHtml(tube.finitura)} · ${escapeHtml(tube.forma)}</div>
                                <div class="database-tube-code ${tube.hasCode ? '' : 'missing-code'}">${escapeHtml(tube.codice || 'CODICE MANCANTE')}</div>
                                ${tube.hasCode ? orderPriorityBadge(tube.priorita) : ''}
                                <div class="database-tube-actions">
                                    <strong>${escapeHtml(tube.quantita)}V</strong>
                                    <button class="action-button database-mini-button" data-db-action="edit-code">Codice</button>
                                    <button class="action-button database-mini-button" data-db-action="move">Sposta</button>
                                    <button class="action-button database-mini-button remove-btn" data-db-action="remove">Modifica</button>
                                </div>
                             </div>`;
                });
                html += '</div>';
            }
            html += '</div>';
        });
        html += '</div></section>';
    });
    html += '</div>';
    tubeDatabaseList.innerHTML = html;
}
function compareTubeDatabaseRows(a, b) {
    const key = tubeDatabaseSort.key;
    let valA = a[key];
    let valB = b[key];
    if (key === 'posizioni') {
        valA = (a.posizioni || []).map(p => p.label).join(' ');
        valB = (b.posizioni || []).map(p => p.label).join(' ');
    }
    const numA = parseFloat(valA);
    const numB = parseFloat(valB);
    let result;
    if (!Number.isNaN(numA) && !Number.isNaN(numB)) {
        result = numA - numB;
    } else {
        result = String(valA || '').localeCompare(String(valB || ''), 'it', { numeric: true });
    }
    return tubeDatabaseSort.dir === 'asc' ? result : -result;
}
async function handleTubeDatabaseClick(event) {
    const actionButton = event.target.closest('[data-db-action]');
    if (actionButton) {
        const action = actionButton.dataset.dbAction;
        if (action === 'toggle-location') {
            const name = actionButton.dataset.location;
            if (name) {
                dbCollapsedLocations[name] = !dbCollapsedLocations[name];
                if (!dbCollapsedLocations[name]) {
                    delete dbCollapsedLocations[name];
                }
                uiPreferences.databaseCollapsedLocations = dbCollapsedLocations;
                saveUiState();
                renderTubeDatabase(tubeDatabaseDebug);
            }
            return;
        }
        if (action === 'toggle-ripiano') {
            const key = actionButton.dataset.collapseKey;
            if (key) {
                dbCollapsedRipiani[key] = !dbCollapsedRipiani[key];
                if (!dbCollapsedRipiani[key]) {
                    delete dbCollapsedRipiani[key];
                }
                uiPreferences.databaseCollapsedRipiani = dbCollapsedRipiani;
                saveUiState();
                renderTubeDatabase(tubeDatabaseDebug);
            }
            return;
        }
        if (action === 'add-ripiano') {
            await addTubeDatabaseRipiano(actionButton.dataset.location);
            return;
        }
        if (action === 'remove-ripiano') {
            if (!isCtrlShiftActive()) return;
            await removeTubeDatabaseRipiano(actionButton.dataset.location, actionButton.dataset.ripiano);
            return;
        }
        if (action === 'remove-scaffolding') {
            if (!isCtrlShiftActive()) return;
            await removeTubeDatabaseScaffolding(actionButton.dataset.location);
            return;
        }
        if (action === 'add-here') {
            openTubeDatabaseModal('add', {
                target_location: actionButton.dataset.location,
                target_ripiano: actionButton.dataset.ripiano
            });
            return;
        }
        if (action === 'edit-code') {
            const card = actionButton.closest('.database-tube-card');
            const source = card || actionButton;
            await editTubeCode({
                misura: source.dataset.misura,
                spessore: source.dataset.spessore,
                materiale: source.dataset.materiale,
                finitura: source.dataset.finitura,
                codice: source.dataset.codice || ''
            });
            return;
        }

        const card = actionButton.closest('.database-tube-card');
        if (!card) return;
        const tube = {
            source_location: card.dataset.location,
            source_ripiano: card.dataset.ripiano,
            misura: card.dataset.misura,
            spessore: card.dataset.spessore,
            materiale: card.dataset.materiale,
            finitura: card.dataset.finitura,
            quantita: card.dataset.quantita
        };
        openTubeDatabaseModal(action, tube);
        return;
    }

    const sortHeader = event.target.closest('[data-db-sort]');
    if (!sortHeader) return;
    const key = sortHeader.dataset.dbSort;
    if (tubeDatabaseSort.key === key) {
        tubeDatabaseSort.dir = tubeDatabaseSort.dir === 'asc' ? 'desc' : 'asc';
    } else {
        tubeDatabaseSort = { key, dir: 'asc' };
    }
    renderTubeDatabase(tubeDatabaseDebug);
}
function openTubeDatabaseModal(operation, data = {}) {
    dbCurrentOperation = { operation, data };
    const isAdd = operation === 'add';
    const isMove = operation === 'move';
    const isRemove = operation === 'remove';

    dbTubeModalTitle.textContent = isAdd ? 'Aggiungi tubo' : isMove ? 'Sposta tubo' : 'Modifica tubo';
    dbTubeModalSource.textContent = isAdd ? '' : `Origine: ${data.source_location} / ${data.source_ripiano}`;

    dbModalMisura.value = data.misura || '';
    dbModalSpessore.value = data.spessore || '';
    dbModalMateriale.value = data.materiale || '304';
    dbModalFinitura.value = data.finitura || '2B';
    dbModalQuantita.value = data.quantita || 1;
    dbModalQuantita.min = isRemove ? '0' : '1';

    [dbModalMisura, dbModalSpessore, dbModalMateriale, dbModalFinitura].forEach(input => {
        input.disabled = !isAdd;
    });

    dbModalTargetSection.style.display = isRemove ? 'none' : 'block';
    populateTargetLocations(data.target_location || data.source_location);
    if (isAdd && data.target_location) {
        dbModalTargetLocation.value = data.target_location;
    }
    populateTargetRipiani(data.target_ripiano || data.source_ripiano);
    dbModalNewRipiano.value = '';

    dbTubeModal.style.display = 'flex';
}
function closeTubeDatabaseModal() {
    if (dbTubeModal) dbTubeModal.style.display = 'none';
    dbCurrentOperation = null;
}
function populateTargetLocations(selectedLocation) {
    if (!dbModalTargetLocation) return;
    const targets = tubeDatabaseTargets || [];
    dbModalTargetLocation.innerHTML = targets.map(target => {
        const selected = target.name === selectedLocation ? ' selected' : '';
        return `<option value="${escapeAttr(target.name)}"${selected}>${escapeHtml(target.name)}</option>`;
    }).join('');
}
function populateTargetRipiani(selectedRipiano) {
    if (!dbModalTargetRipiano || !dbModalTargetLocation) return;
    const locationName = dbModalTargetLocation.value;
    const target = (tubeDatabaseTargets || []).find(item => item.name === locationName);
    const ripiani = target?.ripiani || [];
    dbModalTargetRipiano.innerHTML = ripiani.map(ripiano => {
        const selected = ripiano === selectedRipiano ? ' selected' : '';
        return `<option value="${escapeAttr(ripiano)}"${selected}>${escapeHtml(ripiano)}</option>`;
    }).join('');
}
function tubeModalPayload() {
    const operation = dbCurrentOperation?.operation;
    const data = dbCurrentOperation?.data || {};
    const targetRipiano = (dbModalNewRipiano.value || '').trim() || dbModalTargetRipiano.value;
    const base = {
        misura: dbModalMisura.value.trim(),
        spessore: dbModalSpessore.value.trim(),
        materiale: dbModalMateriale.value,
        finitura: dbModalFinitura.value,
        quantita: parseInt(dbModalQuantita.value, 10) || 0
    };

    if (operation === 'add') {
        return {
            ...base,
            target_location: dbModalTargetLocation.value,
            target_ripiano: targetRipiano
        };
    }

    if (operation === 'move') {
        return {
            ...base,
            source_location: data.source_location,
            source_ripiano: data.source_ripiano,
            target_location: dbModalTargetLocation.value,
            target_ripiano: targetRipiano
        };
    }

    return {
        ...base,
        source_location: data.source_location,
        source_ripiano: data.source_ripiano
    };
}
async function submitTubeDatabaseOperation() {
    if (!dbCurrentOperation) return;
    const payload = tubeModalPayload();
    if (!payload.misura || !payload.spessore || payload.quantita < 0 || (dbCurrentOperation.operation !== 'remove' && payload.quantita <= 0)) {
        alert('Inserisci misura, spessore e una quantità maggiore di zero.');
        return;
    }

    let resp;
    try {
        if (dbCurrentOperation.operation === 'add') {
            resp = await window.pywebview.api.add_tube_database_item(payload);
        } else if (dbCurrentOperation.operation === 'move') {
            resp = await window.pywebview.api.move_tube_database_item(payload);
        } else {
            resp = await window.pywebview.api.set_tube_database_item_quantity(payload);
        }
    } catch (e) {
        console.error(e);
        alert('Errore durante la modifica del Database Tubi.');
        return;
    }

    if (!resp || resp.status !== 'success') {
        alert(resp?.message || 'Errore durante la modifica del Database Tubi.');
        return;
    }

    closeTubeDatabaseModal();
    await loadTubeDatabase();
}
function clearTubeDatabaseFilters() {
    if (dbFilterMisura) dbFilterMisura.value = '';
    if (dbFilterSpessore) dbFilterSpessore.value = '';
    if (dbFilterForma) dbFilterForma.value = 'tutti';
    if (dbFilterMateriale) dbFilterMateriale.value = 'tutti';
    if (dbFilterFinitura) dbFilterFinitura.value = 'tutti';
    if (dbFilterCodice) dbFilterCodice.value = 'tutti';
    loadTubeDatabase();
}
async function editTubeCode(data) {
    if (!data || !data.misura || !data.spessore) return;
    const label = `${data.misura}x${data.spessore} ${data.materiale || ''} ${data.finitura || ''}`.trim();
    const value = prompt(`Codice per ${label}\nUna misura puo avere un solo codice. Lascia vuoto per rimuoverlo.`, data.codice || '');
    if (value === null) return;
    try {
        const resp = await window.pywebview.api.set_tube_code_catalog_entry({
            misura: data.misura,
            spessore: data.spessore,
            materiale: data.materiale,
            finitura: data.finitura,
            code: value
        });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante salvataggio codice.');
            return;
        }
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante salvataggio codice.');
    }
}
async function addManualTubeCode() {
    const misura = prompt('Misura tubo (es. 101.6 oppure 50x50):');
    if (misura === null || !misura.trim()) return;
    const spessore = prompt('Spessore:', '2');
    if (spessore === null || !spessore.trim()) return;
    const materiale = prompt('Materiale:', '304');
    if (materiale === null || !materiale.trim()) return;
    const finitura = prompt('Finitura:', '2B');
    if (finitura === null || !finitura.trim()) return;
    const code = prompt(`Codice per ${misura.trim()} x ${spessore.trim()} ${materiale.trim()} ${finitura.trim()}:`);
    if (code === null || !code.trim()) return;

    try {
        const resp = await window.pywebview.api.set_tube_code_catalog_entry({
            misura: misura.trim(),
            spessore: spessore.trim(),
            materiale: materiale.trim(),
            finitura: finitura.trim(),
            code: code.trim()
        });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante il salvataggio del codice.');
            return;
        }
        alert('Codice salvato nel catalogo condiviso.');
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante il salvataggio del codice.');
    }
}
async function addTubeDatabaseScaffolding() {
    const name = prompt('Nome nuova scaffalatura:');
    if (!name || !name.trim()) return;
    try {
        const resp = await window.pywebview.api.add_tube_database_scaffolding({ name: name.trim() });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante aggiunta scaffalatura.');
            return;
        }
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante aggiunta scaffalatura.');
    }
}
async function removeTubeDatabaseScaffolding(locationName) {
    if (!locationName) return;
    try {
        const resp = await window.pywebview.api.remove_tube_database_scaffolding({ name: locationName });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante rimozione scaffalatura.');
            return;
        }
        delete dbCollapsedLocations[locationName];
        uiPreferences.databaseCollapsedLocations = dbCollapsedLocations;
        await saveUiState();
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante rimozione scaffalatura.');
    }
}
async function addTubeDatabaseRipiano(locationName) {
    if (!locationName) return;
    const ripiano = prompt('Nome nuovo ripiano/zona (lascia vuoto per automatico):') || '';
    try {
        const resp = await window.pywebview.api.add_tube_database_ripiano({ location: locationName, ripiano: ripiano.trim() });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante aggiunta ripiano.');
            return;
        }
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante aggiunta ripiano.');
    }
}
async function removeTubeDatabaseRipiano(locationName, ripianoName) {
    if (!locationName || !ripianoName) return;
    try {
        const resp = await window.pywebview.api.remove_tube_database_ripiano({ location: locationName, ripiano: ripianoName });
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante rimozione ripiano.');
            return;
        }
        delete dbCollapsedRipiani[databaseRipianoKey(locationName, ripianoName)];
        uiPreferences.databaseCollapsedRipiani = dbCollapsedRipiani;
        await saveUiState();
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante rimozione ripiano.');
    }
}
function setAllDatabaseLocationsCollapsed(collapsed) {
    dbCollapsedLocations = {};
    if (collapsed) {
        (tubeDatabaseLocations || []).forEach(location => {
            dbCollapsedLocations[location.name] = true;
        });
    }
    uiPreferences.databaseCollapsedLocations = dbCollapsedLocations;
    saveUiState();
    renderTubeDatabase(tubeDatabaseDebug);
}
function setAllDatabaseRipianiCollapsed(collapsed) {
    dbCollapsedRipiani = {};
    if (collapsed) {
        (tubeDatabaseLocations || []).forEach(location => {
            (location.ripiani || []).forEach(ripiano => {
                dbCollapsedRipiani[databaseRipianoKey(location.name, ripiano.name)] = true;
            });
        });
    }
    uiPreferences.databaseCollapsedRipiani = dbCollapsedRipiani;
    saveUiState();
    renderTubeDatabase(tubeDatabaseDebug);
}
async function importTubeDatabase() {
    if (!confirm('Importare il Database Tubi dal file Excel configurato? Il database attuale verra copiato in _Backups e poi sostituito.')) {
        return;
    }
    tubeDatabaseStatus.textContent = 'Importazione da Excel in corso...';
    try {
        const resp = await window.pywebview.api.import_tube_database_from_excel();
        if (resp && resp.status === 'success') {
            alert(`Importazione completata.\nUbicazioni: ${resp.locations_count}\nRighe: ${resp.rows_count}\nQuantita totale: ${resp.total_quantity}`);
            await loadTubeDatabase();
        } else {
            alert(resp?.message || 'Errore durante importazione Excel.');
            tubeDatabaseStatus.textContent = resp?.message || 'Errore durante importazione Excel.';
        }
    } catch (e) {
        console.error(e);
        alert('Errore durante importazione Excel.');
    }
}
async function validateTubeDatabase() {
    tubeDatabaseStatus.textContent = 'Validazione contro Excel in corso...';
    try {
        const resp = await window.pywebview.api.validate_tube_database();
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante validazione.');
            await loadTubeDatabase();
            return;
        }

        const mismatches = resp.mismatches || [];
        if (mismatches.length === 0) {
            alert(`Validazione completata: nessuna differenza.\nRighe database: ${resp.database_rows}\nRighe Excel: ${resp.excel_rows}`);
        } else {
            const preview = mismatches.slice(0, 12).map(item =>
                `${item.misura} x ${item.spessore} ${item.materiale || '-'} ${item.finitura}: JSON ${item.database}, Excel ${item.excel}`
            ).join('\n');
            alert(`Validazione completata con ${mismatches.length} differenze.\n\n${preview}${mismatches.length > 12 ? '\n...' : ''}`);
        }
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante validazione.');
    }
}
async function importTubeCodes() {
    try {
        const resp = await window.pywebview.api.import_tube_code_catalog();
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante importazione codici.');
            return;
        }
        alert(`Codici importati.\nFonti: ${resp.sources_count}\nRighe importate: ${resp.rows_imported}\nVoci catalogo: ${resp.entries_count}`);
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante importazione codici.');
    }
}
async function generateAdhocDocx() {
    try {
        const resp = await window.pywebview.api.generate_adhoc_docx();
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante generazione Lista ADHOC.');
            return;
        }
        alert(`Lista ADHOC generata:\n${resp.path}`);
    } catch (e) {
        console.error(e);
        alert('Errore durante generazione Lista ADHOC.');
    }
}
async function generateTubeCodesDocx() {
    try {
        const resp = await window.pywebview.api.generate_tube_codes_docx();
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante generazione Lista Codici.');
            return;
        }
        alert(`Lista Codici generata:\n${resp.path}\n\nTubi: ${resp.rows_count}\nCodici mancanti: ${resp.missing_codes_count}`);
    } catch (e) {
        console.error(e);
        alert('Errore durante generazione Lista Codici.');
    }
}
async function generateMultiLocationTubesDocx() {
    try {
        const resp = await window.pywebview.api.generate_multi_location_tubes_docx();
        if (!resp || resp.status !== 'success') {
            alert(
                resp?.message
                || 'Errore durante generazione lista tubi multi-posizione.'
            );
            return;
        }
        alert(
            'Lista tubi multi-posizione generata:\n'
            + String(resp.path || '')
            + '\n\nTipi tubo: '
            + String(resp.rows_count ?? 0)
            + '\nPosizioni totali elencate: '
            + String(resp.positions_count ?? 0)
        );
    } catch (e) {
        console.error(e);
        alert(
            'Errore durante generazione lista tubi multi-posizione.'
        );
    }
}

function orderPriorityTubeLabel(row) {
    const misura = String(row.misura || '').split('x').map(part => part.replace('.', ',')).join('x');
    const spessore = String(row.spessore || '').replace('.', ',');
    const prefix = row.forma === 'tondo' ? '\u00d8' : '';
    return `${prefix}${misura}x${spessore} ${row.materiale || ''} ${row.finitura || ''}`.trim();
}
function filteredOrderPriorityRows() {
    const query = String(orderPrioritySearch?.value || '').trim().toLowerCase();
    if (!query) return orderPriorityRows;
    return orderPriorityRows.filter(row => [
        row.codice,
        row.misura,
        row.spessore,
        row.materiale,
        row.finitura,
        row.forma,
        row.priorita,
    ].some(value => String(value || '').toLowerCase().includes(query)));
}
function updateOrderPriorityStatus(visibleCount = filteredOrderPriorityRows().length) {
    if (!orderPriorityStatus) return;
    orderPriorityStatus.textContent = `${orderPriorityRows.length} tubi codificati, ${visibleCount} visibili, ${orderPrioritySelected.size} selezionati.`;
}
function renderOrderPriorityRows() {
    if (!orderPriorityRowsContainer) return;
    const visibleRows = filteredOrderPriorityRows();
    orderPriorityRowsContainer.innerHTML = visibleRows.map(row => {
        const priority = orderPriorityDraft.get(row.key) || row.priorita || 'media';
        const checked = orderPrioritySelected.has(row.key) ? ' checked' : '';
        return `<label class="order-priority-cell order-priority-check-cell">
                    <input type="checkbox" class="order-priority-check" data-order-key="${escapeAttr(row.key)}"${checked}>
                </label>
                <div class="order-priority-cell database-code">${escapeHtml(row.codice)}</div>
                <div class="order-priority-cell">${escapeHtml(orderPriorityTubeLabel(row))}</div>
                <div class="order-priority-cell order-priority-quantity">${escapeHtml(row.quantitaTotale)}</div>
                <div class="order-priority-cell">
                    <select class="search-select order-priority-select" data-order-key="${escapeAttr(row.key)}">
                        <option value="bassa"${priority === 'bassa' ? ' selected' : ''}>Bassa</option>
                        <option value="media"${priority === 'media' ? ' selected' : ''}>Media</option>
                        <option value="alta"${priority === 'alta' ? ' selected' : ''}>Alta</option>
                    </select>
                </div>`;
    }).join('');
    if (!visibleRows.length) {
        orderPriorityRowsContainer.innerHTML = '<div class="order-priority-empty">Nessun tubo codificato trovato.</div>';
    }
    if (orderPrioritySelectAll) {
        orderPrioritySelectAll.checked = visibleRows.length > 0 && visibleRows.every(row => orderPrioritySelected.has(row.key));
        orderPrioritySelectAll.indeterminate = visibleRows.some(row => orderPrioritySelected.has(row.key)) && !orderPrioritySelectAll.checked;
    }
    updateOrderPriorityStatus(visibleRows.length);
}
async function openOrderPriorityModal() {
    try {
        const response = await window.pywebview.api.get_tube_order_priorities();
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Impossibile caricare le priorita ordini.');
            return;
        }
        orderPriorityRows = response.rows || [];
        orderPriorityDraft = new Map(orderPriorityRows.map(row => [row.key, row.priorita || 'media']));
        orderPrioritySelected = new Set();
        if (orderPrioritySearch) orderPrioritySearch.value = '';
        renderOrderPriorityRows();
        document.body.classList.add('modal-scroll-locked');
        orderPriorityModal.style.display = 'flex';
    } catch (error) {
        console.error(error);
        alert('Impossibile caricare le priorita ordini.');
    }
}
function closeOrderPriorityModal() {
    if (orderPriorityModal) orderPriorityModal.style.display = 'none';
    document.body.classList.remove('modal-scroll-locked');
}
function toggleAllVisibleOrderPriorities() {
    const checked = !!orderPrioritySelectAll?.checked;
    filteredOrderPriorityRows().forEach(row => {
        if (checked) orderPrioritySelected.add(row.key);
        else orderPrioritySelected.delete(row.key);
    });
    renderOrderPriorityRows();
}
function handleOrderPriorityRowChange(event) {
    const key = event.target?.dataset?.orderKey;
    if (!key) return;
    if (event.target.classList.contains('order-priority-check')) {
        if (event.target.checked) orderPrioritySelected.add(key);
        else orderPrioritySelected.delete(key);
        renderOrderPriorityRows();
        return;
    }
    if (event.target.classList.contains('order-priority-select')) {
        orderPriorityDraft.set(key, event.target.value);
    }
}
function applyBulkOrderPriority() {
    if (!orderPrioritySelected.size) {
        if (orderPriorityStatus) orderPriorityStatus.textContent = 'Seleziona almeno un tubo da modificare.';
        return;
    }
    const priority = document.getElementById('order-priority-bulk-value')?.value || 'media';
    orderPrioritySelected.forEach(key => orderPriorityDraft.set(key, priority));
    renderOrderPriorityRows();
}
async function saveOrderPriorities() {
    const items = orderPriorityRows.map(row => ({
        key: row.key,
        priorita: orderPriorityDraft.get(row.key) || row.priorita || 'media',
    }));
    if (!items.length) return;
    try {
        const response = await window.pywebview.api.set_tube_order_priorities({ items });
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Errore durante il salvataggio delle priorita.');
            return;
        }
        closeOrderPriorityModal();
        await loadTubeDatabase();
    } catch (error) {
        console.error(error);
        alert('Errore durante il salvataggio delle priorita.');
    }
}
async function generateTubeOrderTxt() {
    try {
        const response = await window.pywebview.api.generate_tube_order_txt();
        if (response?.status === 'empty') {
            alert(response.message || 'Nessun tubo ha raggiunto la soglia di riordino.');
            return;
        }
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Errore durante la generazione della lista ordine.');
            return;
        }
        alert(`Lista ordine generata:\n${response.path}\n\nTubi da ordinare: ${response.rows_count}`);
    } catch (error) {
        console.error(error);
        alert('Errore durante la generazione della lista ordine.');
    }
}
async function resetAdhocBaseline() {
    if (!isCtrlShiftActive()) return;
    try {
        const resp = await window.pywebview.api.reset_adhoc_baseline();
        if (!resp || resp.status !== 'success') {
            alert(resp?.message || 'Errore durante azzeramento ADHOC.');
            return;
        }
        alert(`Baseline ADHOC aggiornata.\nRighe salvate nel backlog precedente: ${resp.rows_logged}`);
        await loadTubeDatabase();
    } catch (e) {
        console.error(e);
        alert('Errore durante azzeramento ADHOC.');
    }
}
async function selectFolderAndReload() {
    try {
        const response = await window.pywebview.api.select_and_save_da_fare_folder();
        if (response.status === 'success') {
            await initialize();
        } else if (response.status !== 'cancelled') {
            alert(`Error saving folder path: ${response.message}`);
        }
    } catch(e) {
        alert("Failed to open folder dialog.");
        console.error(e);
    }
}
function serializeNestingResultCache() {
    const serialized = {};
    nestingResultCache.forEach((entry, tubeType) => {
        if (
            !entry
            || typeof entry.signature !== 'string'
            || !Array.isArray(entry.rods)
        ) return;
        serialized[tubeType] = {
            signature: entry.signature,
            rods: entry.rods,
            backendCacheHit: !!entry.backendCacheHit
        };
    });
    return serialized;
}

function restoreNestingResultCache(raw) {
    nestingResultCache = new Map();
    Object.entries(raw || {}).forEach(([tubeType, entry]) => {
        if (
            !entry
            || typeof entry.signature !== 'string'
            || !Array.isArray(entry.rods)
        ) return;
        nestingResultCache.set(tubeType, {
            signature: entry.signature,
            rods: entry.rods,
            backendCacheHit: !!entry.backendCacheHit
        });
    });
}

function pruneNestingCacheAgainstCurrentData() {
    const groupsByType = new Map(
        (allTubeData || []).map(group => [group.tubeType, group])
    );
    let changed = false;

    Array.from(nestingResultCache.entries()).forEach(
        ([tubeType, cached]) => {
            const group = groupsByType.get(tubeType);
            if (!group) {
                nestingResultCache.delete(tubeType);
                nestingErrorByTube.delete(tubeType);
                changed = true;
                return;
            }

            const context = buildGroupNestingContext(group);
            const signature = buildClientNestingSignature(
                group,
                context.piecesToNest
            );
            if (cached.signature !== signature) {
                nestingResultCache.delete(tubeType);
                nestingErrorByTube.delete(tubeType);
                changed = true;
            }
        }
    );
    return changed;
}

async function saveUiState() {
    await window.pywebview.api.save_ui_state({
        daFareOverrides: daFareOverrides,
        uiPreferences: uiPreferences,
        lockedRods: lockedRods,
        nestingResultCache: serializeNestingResultCache()
    });
}


// --- Core UI Rendering ---
function invalidateNestingCache(tubeType = null) {
    if (tubeType) {
        nestingResultCache.delete(tubeType);
        nestingErrorByTube.delete(tubeType);
        return;
    }
    nestingResultCache.clear();
    nestingErrorByTube.clear();
}

function nestingInstanceKeySignature(segments) {
    return (segments || [])
        .map(segment => String(segment?.instanceKey || ''))
        .filter(Boolean)
        .sort((a, b) => a.localeCompare(b))
        .join('\u001f');
}

function retainCachedNestingAfterRodLock(tubeType, lockedSegmentKeys, cachedBeforeLock) {
    if (!cachedBeforeLock || !Array.isArray(cachedBeforeLock.rods)) {
        return false;
    }

    const lockedSignature = (lockedSegmentKeys || [])
        .map(key => String(key || ''))
        .filter(Boolean)
        .sort((a, b) => a.localeCompare(b))
        .join('\u001f');
    if (!lockedSignature) return false;

    const lockedIndex = cachedBeforeLock.rods.findIndex(rod => (
        nestingInstanceKeySignature(rod?.segments) === lockedSignature
    ));
    if (lockedIndex < 0) return false;

    const remainingRods = cachedBeforeLock.rods.filter(
        (_rod, index) => index !== lockedIndex
    );
    const group = (allTubeData || []).find(item => item.tubeType === tubeType);
    if (!group) return false;

    const context = buildGroupNestingContext(group);
    const freeSignature = nestingInstanceKeySignature(context.piecesToNest);
    const cachedRemainingSignature = nestingInstanceKeySignature(
        remainingRods.flatMap(rod => rod?.segments || [])
    );

    // Reuse only when removing the locked rod leaves exactly the currently
    // free instances. Any quantity/file change forces a fresh calculation.
    if (freeSignature !== cachedRemainingSignature) {
        return false;
    }

    const signature = buildClientNestingSignature(
        group,
        context.piecesToNest
    );
    nestingResultCache.set(tubeType, {
        ...cachedBeforeLock,
        signature,
        rods: remainingRods
    });
    nestingErrorByTube.delete(tubeType);
    return true;
}

function buildGroupNestingContext(group) {
    const pieceInstances = buildPieceInstances(group?.pieces || []);
    const lockedForTube = reconcileLockedRodsForTube(group.tubeType, pieceInstances);
    const lockedInstanceKeys = new Set();

    lockedForTube.forEach(rod => {
        (rod.segments || []).forEach(segment => {
            if (!segment.done && segment.instanceKey) {
                lockedInstanceKeys.add(segment.instanceKey);
            }
        });
    });

    const piecesToNest = pieceInstances.filter(
        segment => !lockedInstanceKeys.has(segment.instanceKey)
    );

    return { pieceInstances, lockedForTube, piecesToNest };
}

function buildClientNestingSignature(group, piecesToNest) {
    const sourcePieces = new Map(
        (group?.pieces || []).map(piece => [piece.id, piece])
    );

    const compact = (piecesToNest || []).map(segment => {
        const source = sourcePieces.get(segment.sourceId);
        const part = source?.tubePart || {};
        return [
            segment.instanceKey,
            Number(segment.length) || 0,
            source?.filePath || '',
            part.part_fingerprint || '',
            part.source_sha256 || ''
        ];
    }).sort((a, b) => String(a[0]).localeCompare(String(b[0])));

    return JSON.stringify([
        'optimizer-cache-v8',
        nestingSettingsKey,
        group?.tubeType || '',
        compact
    ]);
}

function cachedNestingForGroup(group, context) {
    const signature = buildClientNestingSignature(group, context.piecesToNest);
    const cached = nestingResultCache.get(group.tubeType);
    if (!cached || cached.signature !== signature) {
        return { signature, rods: null };
    }
    return { signature, rods: cached.rods || [] };
}

// Progress snapshots are read from the backend worker, rather than a fake
// countdown. The displayed ETA remains approximate and can change as
// geometry becomes more expensive or the optimizer finds more candidates.
function nestingJobId(tubeType, mode) {
    return mode + '-' + Date.now().toString(36) + '-' +
        Math.random().toString(36).slice(2) + '-' + tubeType.length;
}
function nestingEtaText(seconds) {
    const value = Number(seconds);
    if (!Number.isFinite(value) || value < 0) return 'ETA in aggiornamento';
    const rounded = Math.ceil(value);
    if (rounded < 60) return '~' + rounded + ' s';
    return '~' + Math.floor(rounded / 60) + ' min ' + (rounded % 60) + ' s';
}
function showNestingProgress(tubeType, payload) {
    const stage = payload?.stage || 'Calcolo geometrico';
    const percent = Number(payload?.percent);
    const pct = payload?.percent != null && Number.isFinite(percent)
        ? percent.toFixed(0) + '% · ' : '';
    const mode = payload?.mode === 'deep' ? 'Limite ricerca' : 'ETA stimata';
    const estimate = payload?.estimateExceeded ? 'stima superata' :
        nestingEtaText(payload?.etaSeconds);
    const text = stage + ' · ' + pct + mode + ': ' + estimate;
    nestingProgressByTube.set(tubeType, text);
    document.querySelectorAll('[data-nesting-progress-tube]').forEach(node => {
        if (node.dataset.nestingProgressTube === tubeType) {
            node.textContent = text;
        }
    });
}
async function withNestingProgress(tubeType, mode, job, itemCount = 0) {
    const jobId = nestingJobId(tubeType, mode);
    let polling = false;
    let stopped = false;
    const poll = async () => {
        if (polling || stopped) return;
        polling = true;
        try {
            const state = await window.pywebview.api.get_nesting_job_status(jobId);
            if (!stopped && state && !state.done) {
                showNestingProgress(tubeType, {...state, mode});
            }
        } catch (err) {
            console.debug('[TubeNest] Progress status unavailable:', err);
        } finally {
            polling = false;
        }
    };
    const initialEta = mode === 'deep'
        ? Math.min(300, Math.max(35, 15 + 2.3 * itemCount))
        : Math.max(2, 0.20 * itemCount);
    const started = Date.now();
    const timer = setInterval(() => {
        // Preserve a useful approximate countdown if a particular pywebview
        // bridge serializes progress requests behind the long-running call.
        const current = nestingProgressByTube.get(tubeType);
        if (!polling && !stopped) void poll();
        if (!stopped && current?.startsWith('Avvio')) {
            showNestingProgress(tubeType, {
                stage: mode === 'deep' ? 'Avvio ottimizzazione approfondita'
                    : 'Avvio nesting',
                etaSeconds: Math.max(0, initialEta-(Date.now()-started)/1000),
                estimateExceeded: mode !== 'deep' &&
                    (Date.now()-started)/1000 > initialEta,
                mode
            });
        }
    }, 950);
    showNestingProgress(tubeType, {
        stage: mode === 'deep' ? 'Avvio ottimizzazione approfondita' : 'Avvio nesting',
        etaSeconds: initialEta, mode
    });
    try {
        return await job(jobId);
    } finally {
        stopped = true;
        clearInterval(timer);
        nestingProgressByTube.delete(tubeType);
    }
}

function nestingApiGroup(tubeType, pieces) {
    const group = (allTubeData || []).find(g => g.tubeType === tubeType);
    const sources = {};
    const originals = new Map((group?.pieces || []).map(p => [p.id, p]));
    (pieces || []).forEach(segment => {
        const sourceId = String(segment.sourceId || '');
        if (!sourceId || sources[sourceId]) return;
        const source = originals.get(segment.sourceId);
        sources[sourceId] = {
            sourceId,
            tubePart: source?.tubePart || null,
            filePath: source?.filePath || '',
            fileName: source?.fileName || ''
        };
    });
    return {
        tubeType, sources,
        pieces: (pieces || []).map(s => ({
            instanceKey: s.instanceKey,
            sourceId: s.sourceId,
            length: s.length,
        })),
    };
}
function hydrateCalculatedRods(rawRods, originalSegments) {
    const original = new Map((originalSegments || []).map(
        segment => [segment.instanceKey, segment]
    ));
    return (rawRods || []).map(rod => ({
        ...rod,
        segments: (rod.placements || []).map(placement => {
            const segment = original.get(placement.instance_key);
            if (!segment) throw new Error(
                'Nesting returned unknown instance ' + placement.instance_key
            );
            return {...segment, nestPlacement: placement};
        })
    }));
}

async function optimizeGroupNesting(tubeType) {
    if (!tubeType || nestingLoadingGroups.has(tubeType) ||
        nestingAggressiveGroups.has(tubeType)) return;
    const group = (allTubeData || []).find(g => g.tubeType === tubeType);
    if (!group) return;
    const context = buildGroupNestingContext(group);
    const {signature, rods} = cachedNestingForGroup(group, context);
    if (!rods?.length || !context.piecesToNest.length) return;
    const epoch = nestingCacheResetEpoch;
    nestingAggressiveGroups.add(tubeType);
    renderUI();
    try {
        const response = await withNestingProgress(
            tubeType, 'deep',
            jobId => window.pywebview.api.optimize_calculated_nesting({
                jobId, group: nestingApiGroup(tubeType, context.piecesToNest),
                // Keep all backend rod metadata for lossless fallback.
                // Only UI-specific segment objects are removed.
                rods: rods.map(({segments, ...backendRod}) => backendRod),
                rodLength: 6000,
            }),
            context.piecesToNest.length
        );
        if (response?.status !== 'success') {
            throw new Error(response?.message || 'Ottimizzazione approfondita fallita.');
        }
        const updatedGroup = (allTubeData || []).find(g => g.tubeType === tubeType);
        if (!updatedGroup ||
            buildClientNestingSignature(
                updatedGroup, buildGroupNestingContext(updatedGroup).piecesToNest
            ) !== signature || epoch !== nestingCacheResetEpoch) {
            alert('Nesting non applicato: i pezzi sono cambiati durante il calcolo.');
            return;
        }
        const improved = hydrateCalculatedRods(
            response.rods, context.piecesToNest
        );
        const oldCount = rods.length, newCount = improved.length;
        const oldUsed = rods.reduce((n, r) => n + Number(r.used || 0), 0);
        const newUsed = improved.reduce((n, r) => n + Number(r.used || 0), 0);
        const stats = response.stats || {};
        const reservedText = (stats.reservedPieces ?? 0) +
            ' pezzi riservati (max ' +
            (stats.reserveThresholdMm ?? 5000) + ' mm)';
        if (stats.keptOriginal) {
            alert('Ricerca completata: nessun miglioramento valido rispetto al nesting attuale. ' +
                reservedText + '. Tentativi geometrici: ' + (stats.trials ?? '—') +
                '. Inserimenti mirati valutati: ' + (stats.guidedTrials ?? 0) +
                '. Tentativi di eliminazione: ' +
                (stats.rodEliminationAttempts ?? 0) + '.');
            return;
        }
        // The Python solver has already checked physical validity and the
        // material budget, including concentration improvements with a
        // small extra cut gap. Do not apply a second 15mm veto here.
        if (newCount > oldCount) {
            throw new Error('La ricerca ha restituito più verghe del nesting iniziale.');
        }
        nestingResultCache.set(tubeType, {
            signature, rods: improved,
            backendCacheHit: false, deepOptimized: true,
        });
        await saveUiState();
        const beforeFill = Number(stats.initialFillConcentration);
        const afterFill = Number(stats.finalFillConcentration);
        const fillText = Number.isFinite(beforeFill) && Number.isFinite(afterFill)
            ? ' · concentrazione riempimento: ' +
                beforeFill.toFixed(3) + ' → ' + afterFill.toFixed(3)
            : '';
        alert('Ottimizzazione completata. Verghe: ' + oldCount + ' → ' +
            newCount + '. Lunghezza occupata totale: ' +
            oldUsed.toFixed(1) + ' → ' + newUsed.toFixed(1) +
            ' mm' + fillText + '. ' + reservedText +
            '. Tentativi geometrici: ' + (stats.trials ?? '—') +
            '. Inserimenti mirati: ' + (stats.guidedMoves ?? 0) +
            '. Tentativi di eliminazione verghe: ' +
            (stats.rodEliminationAttempts ?? 0) + '.');
    } catch (error) {
        console.error('[TubeNest DEEP] Optimization failed', error);
        alert(error?.message || 'Errore ottimizzazione approfondita.');
    } finally {
        nestingAggressiveGroups.delete(tubeType);
        nestingProgressByTube.delete(tubeType);
        renderUI();
    }
}

async function ensureGroupNesting(tubeType) {
    if (!tubeType || nestingLoadingGroups.has(tubeType)) return;

    const group = (allTubeData || []).find(item => item.tubeType === tubeType);
    if (!group) return;

    const context = buildGroupNestingContext(group);
    const signature = buildClientNestingSignature(group, context.piecesToNest);
    const cached = nestingResultCache.get(tubeType);
    if (cached && cached.signature === signature) return cached.rods || [];
    const requestEpoch = nestingCacheResetEpoch;

    nestingLoadingGroups.add(tubeType);
    nestingActiveGenerationByTube.set(tubeType, requestEpoch);
    nestingErrorByTube.delete(tubeType);
    renderUI();

    try {
        const groups = await withNestingProgress(
            tubeType, 'fast',
            jobId => nestGroupsBackend(
                [{ tubeType, pieces: context.piecesToNest }], 6000, jobId
            ),
            context.piecesToNest.length
        );
        const result = groups[0] || { tubeType, rods: [] };

        // Do not store stale work if quantities/locks changed while Python was
        // calculating this group.
        const latestGroup = (allTubeData || []).find(item => item.tubeType === tubeType);
        if (latestGroup) {
            const latestContext = buildGroupNestingContext(latestGroup);
            const latestSignature = buildClientNestingSignature(latestGroup, latestContext.piecesToNest);
            if (latestSignature === signature && requestEpoch === nestingCacheResetEpoch) {
                nestingResultCache.set(tubeType, {
                    signature,
                    rods: result.rods || [],
                    backendCacheHit: !!result.cacheHit
                });
                await saveUiState();
            } else {
                console.warn(
                    '[TubeNest UI] completed result discarded because the nesting input changed',
                    {
                        tubeType,
                        requestedSignature: signature,
                        latestSignature
                    }
                );
            }
        }
        return result.rods || [];
    } catch (error) {
        console.error(`Nesting failed for ${tubeType}:`, error);
        if (requestEpoch === nestingCacheResetEpoch) {
            nestingErrorByTube.set(tubeType, error?.message || String(error));
        }
        return [];
    } finally {
        if (nestingActiveGenerationByTube.get(tubeType) === requestEpoch) {
            nestingActiveGenerationByTube.delete(tubeType);
            nestingLoadingGroups.delete(tubeType);
            renderUI();
        }
    }
}

async function renderUI() {
    if (mainContainer.style.display === 'none') return;
    ++nestingRenderSequence;

    const nextAvailableSegmentMap = new Map();
    const nextCurrentPieceMap = new Map();
    const nextCurrentPieceByLogicalKey = new Map();
    const groupsToStart = [];

    const sortedTubeGroups = sortTubeGroups(allTubeData || []);

    (allTubeData || []).forEach(group => {
        (group.pieces || []).forEach(piece => {
            nextCurrentPieceMap.set(piece.id, piece);
            nextCurrentPieceByLogicalKey.set(
                piece.logicalKey || stablePieceKey(piece.filePath),
                piece
            );
        });
    });

    availableSegmentMap = nextAvailableSegmentMap;
    currentPieceMap = nextCurrentPieceMap;
    currentPieceByLogicalKey = nextCurrentPieceByLogicalKey;

    mainContainer.innerHTML = '';
    renderIgsWarningBanner();
    renderZzxWarningBanner();

    if (!allTubeData || allTubeData.length === 0) {
        mainContainer.insertAdjacentHTML('beforeend', '<p>No tubes found.</p>');
        return;
    }

    mainContainer.insertAdjacentHTML('beforeend', renderNestingGlobalControls());

    sortedTubeGroups.forEach(group => {
        const isExpanded = !!expandedState[group.tubeType];
        const groupDiv = document.createElement('div');
        groupDiv.className = 'tube-group';

        const header = document.createElement('div');
        header.className = 'tube-header';
        header.dataset.tubeType = group.tubeType;
        const headerText = isExpanded ? `▼ ${group.tubeType}` : `► ${group.tubeType}`;
        const styledHeaderText = headerText.replace(/316/g, '<span class="material-316">316</span>');
        header.innerHTML = `<span class="tube-header-label">${styledHeaderText}</span>
            <button class="action-button icon-button tube-location-button" data-action="search-tube-location" data-tube-type="${escapeAttr(group.tubeType)}" title="Mostra ubicazioni tubo" aria-label="Mostra ubicazioni tubo">&#128269;</button>`;

        const detailsDiv = document.createElement('div');
        detailsDiv.className = 'tube-details';
        detailsDiv.style.display = isExpanded ? 'block' : 'none';

        if (isExpanded) {
            const context = buildGroupNestingContext(group);

            const { rods: cachedRods } = cachedNestingForGroup(group, context);
            const isLoading = nestingLoadingGroups.has(group.tubeType);
            const error = nestingErrorByTube.get(group.tubeType);
            const nestedRods = cachedRods || [];

            // The lock button must capture the exact segment objects shown in
            // the calculated rods, including nestPlacement. Previously this
            // map was filled from pre-optimizer piecesToNest, which silently
            // dropped placement metadata every time a rod was locked.
            if (cachedRods !== null) {
                nestedRods.forEach(rod => {
                    (rod.segments || []).forEach(segment => {
                        nextAvailableSegmentMap.set(segment.instanceKey, segment);
                    });
                });
            } else {
                // While nesting has not completed yet, retain the raw instances
                // for drag/drop bookkeeping. No calculated rod can be locked
                // from these objects because no rod is rendered yet.
                context.piecesToNest.forEach(segment => {
                    nextAvailableSegmentMap.set(segment.instanceKey, segment);
                });
            }

            let statusHtml = '';
            if (isLoading) {
                statusHtml = '<div class="nesting-group-status" data-nesting-progress-tube="' +
                    escapeAttr(group.tubeType) + '">' +
                    escapeHtml(nestingProgressByTube.get(group.tubeType) ||
                    'Calcolo nesting geometrico in corso...') + '</div>';
            } else if (error) {
                statusHtml = `<div class="nesting-group-status nesting-group-error">Errore nesting: ${escapeHtml(error)}</div>`;
            } else if (cachedRods === null) {
                statusHtml = '<div class="nesting-group-status">Avvio calcolo nesting...</div>';
                groupsToStart.push(group.tubeType);
            }

            detailsDiv.innerHTML = statusHtml;
            detailsDiv.innerHTML += renderRodsHTML(
                group.tubeType,
                context.lockedForTube,
                nestedRods
            );
            detailsDiv.innerHTML += renderPieceListHTML(
                group.pieces,
                group.tubeType
            );
        }

        groupDiv.appendChild(header);
        groupDiv.appendChild(detailsDiv);
        mainContainer.appendChild(groupDiv);
    });

    // availableSegmentMap references the same Map object assigned above.
    // Populate it after all expanded-group contexts were built.
    availableSegmentMap = nextAvailableSegmentMap;
    updateGuardedButtonStates();

    groupsToStart.forEach(tubeType => {
        setTimeout(() => ensureGroupNesting(tubeType), 0);
    });
}
function missingIgsEntries() {
    return (unmatchedIgsFiles || []).filter(item => item.type !== 'quantity_mismatch');
}

function quantityOnlyIgsEntries() {
    return (unmatchedIgsFiles || []).filter(item => item.type === 'quantity_mismatch');
}

function appendIgsWarningRow(list, item, isMissing) {
    const row = document.createElement('li');
    const text = document.createElement('span');
    text.textContent = isMissing
        ? `${item.relativePath}  →  manca ${item.expectedZzxName}`
        : `${item.relativePath}  →  già presente: ${item.matchedZzxName} (solo quantità diversa)`;
    const actions = document.createElement('span');
    actions.className = 'igs-warning-actions';
    const open = document.createElement('button');
    open.className = 'action-button igs-open-button';
    open.dataset.action = 'open-igs-file';
    open.dataset.filePath = item.filePath;
    open.textContent = 'Apri';
    actions.appendChild(open);
    if (isMissing) {
        const convert = document.createElement('button');
        convert.className = 'action-button igs-open-button button-primary';
        convert.dataset.action = 'convert-missing-igs';
        convert.dataset.filePath = item.filePath;
        convert.textContent = 'Converti ZZX';
        convert.disabled = missingIgsConversionInProgress;
        actions.appendChild(convert);
    }
    row.append(text, actions);
    list.appendChild(row);
}

function renderIgsWarningBanner() {
    const missing = missingIgsEntries();
    const quantity = quantityOnlyIgsEntries();
    if (!missing.length && (!quantity.length || hideQuantityOnlyIgsWarnings)) return;

    const banner = document.createElement('div');
    banner.className = 'igs-warning-banner';

    if (missing.length) {
        const heading = document.createElement('div');
        heading.className = 'igs-warning-title';
        heading.textContent = `Attenzione: ${missing.length} file IGS senza ZZX corrispondente`;
        const all = document.createElement('button');
        all.className = 'action-button button-primary';
        all.textContent = `Converti tutti i ${missing.length} IGS mancanti`;
        all.dataset.action = 'convert-all-missing-igs';
        all.disabled = missingIgsConversionInProgress;
        banner.append(heading, all);
        const list = document.createElement('ul');
        missing.forEach(item => appendIgsWarningRow(list, item, true));
        banner.appendChild(list);
    }

    if (quantity.length && !hideQuantityOnlyIgsWarnings) {
        const details = document.createElement('details');
        details.className = 'igs-quantity-differences';
        const summary = document.createElement('summary');
        summary.textContent = `${quantity.length} differenze solo nella quantità (non sono ZZX mancanti)`;
        details.appendChild(summary);
        const help = document.createElement('p');
        help.textContent = 'Questi file corrispondono nel nome, eccetto Npz. Puoi nascondere permanentemente questi avvisi nelle Impostazioni → Interfaccia.';
        details.appendChild(help);
        const list = document.createElement('ul');
        quantity.forEach(item => appendIgsWarningRow(list, item, false));
        details.appendChild(list);
        banner.appendChild(details);
    }
    mainContainer.appendChild(banner);
}

function showIgsWarningAlertIfNeeded() {
    const missing = missingIgsEntries();
    const quantity = quantityOnlyIgsEntries();
    const signature = missing.map(item => item.filePath).sort().join('|');
    const newMissing = !!signature && signature !== lastIgsWarningSignature;
    lastIgsWarningSignature = signature;
    // Conversion already shows a detailed result. Refresh the warning list
    // without immediately opening another native alert about remaining files.
    if (suppressNextIgsAlert) {
        suppressNextIgsAlert = false;
        return;
    }

    const firstQuantityNotice = quantity.length
        && !hideQuantityOnlyIgsWarnings
        && !quantityIgsPopupDismissed;

    if (!newMissing && !firstQuantityNotice) return;
    const lines = [];
    if (newMissing) {
        const shown = missing.slice(0, 10).map(item => `- ${item.relativePath}`).join('\n');
        lines.push(`${missing.length} file IGS senza ZZX corrispondente:\n${shown}${missing.length > 10 ? '\n...' : ''}`);
    }
    if (firstQuantityNotice) {
        lines.push(`${quantity.length} differenze soltanto nella quantità (es. 1pz / 10pz). Non sono considerate file mancanti e non verranno convertite automaticamente. Puoi nasconderle dalle Impostazioni.`);
        // Dismissed for the entire application session, including later refreshes.
        quantityIgsPopupDismissed = true;
    }
    alert('Confronto IGS / ZZX:\n\n' + lines.join('\n\n'));
}

async function convertMissingIgsEntries(filePaths = null) {
    if (missingIgsConversionInProgress) return;
    const missing = missingIgsEntries();
    const selected = filePaths ? missing.filter(item => filePaths.includes(item.filePath)) : missing;
    if (!selected.length) return;

    const prompt = selected.length === 1
        ? `Convertire in ZZX?\n${selected[0].relativePath}\n\nIl file IGS sarà spostato nella cartella IGS se non è già lì. Il ZZX verrà creato accanto a quella cartella, senza sovrascrivere file esistenti.`
        : `Convertire ${selected.length} file IGS mancanti?\n\nSe necessario, verranno creati i rispettivi sottogruppi IGS e i sorgenti spostati al loro interno. I nuovi ZZX verranno creati fuori dalla cartella IGS. Nessun ZZX esistente sarà sovrascritto.`;
    if (!confirm(prompt)) return;

    missingIgsConversionInProgress = true;
    await renderUI();
    try {
        const result = await window.pywebview.api.convert_missing_igs_files_to_zzx(
            filePaths ? selected.map(item => item.filePath) : null
        );
        if (!result || result.status !== 'success') {
            throw new Error(result?.message || 'Conversione IGS non riuscita.');
        }
        const errors = (result.results || []).filter(row => row.status === 'error');
        const existing = (result.results || []).filter(row => row.status === 'exists');
        let summary = `ZZX creati: ${result.converted || 0}\nGià esistenti (non sovrascritti): ${existing.length}\nErrori: ${errors.length}`;
        if (errors.length) {
            summary += '\n\n' + errors.slice(0, 15).map(row =>
                `- ${row.originalSourcePath || row.sourcePath || '?'}: ${row.message || 'Errore'}`
            ).join('\n');
        }
        alert(summary);
        suppressNextIgsAlert = true;
        await loadTubeData();
    } catch (error) {
        console.error('Conversione IGS mancanti:', error);
        alert(error.message || 'Errore nella conversione IGS.');
    } finally {
        missingIgsConversionInProgress = false;
        await renderUI();
    }
}

function renderZzxWarningBanner() {
    if (!zzxValidationIssues || zzxValidationIssues.length === 0) return;

    const banner = document.createElement('div');
    banner.className = 'igs-warning-banner';

    const uniqueFiles = new Set(zzxValidationIssues.map(item => item.filePath)).size;
    const title = document.createElement('div');
    title.className = 'igs-warning-title';
    title.textContent = `Attenzione: ${uniqueFiles} file ZZX richiedono controllo disegno`;
    banner.appendChild(title);

    const list = document.createElement('ul');
    zzxValidationIssues.slice(0, 25).forEach(item => {
        const li = document.createElement('li');

        const text = document.createElement('span');
        text.textContent = `${item.relativePath}  ->  ${item.message}`;

        const button = document.createElement('button');
        button.className = 'action-button igs-open-button';
        button.dataset.action = 'open-zzx-validation-file';
        button.dataset.filePath = item.filePath;
        button.textContent = 'Apri';

        li.appendChild(text);
        li.appendChild(button);
        list.appendChild(li);
    });
    banner.appendChild(list);

    if (zzxValidationIssues.length > 25) {
        const more = document.createElement('div');
        more.className = 'igs-warning-more';
        more.textContent = `Altri ${zzxValidationIssues.length - 25} problemi non mostrati.`;
        banner.appendChild(more);
    }

    mainContainer.appendChild(banner);
}

function showZzxWarningAlertIfNeeded() {
    const signature = (zzxValidationIssues || [])
        .map(item => `${item.filePath}|${item.type}|${item.message}`)
        .sort()
        .join('|');

    if (!signature) {
        lastZzxWarningSignature = '';
        return;
    }
    if (signature === lastZzxWarningSignature) return;

    lastZzxWarningSignature = signature;

    const uniqueFiles = new Set(zzxValidationIssues.map(item => item.filePath)).size;
    const preview = zzxValidationIssues.slice(0, 10)
        .map(item => `- ${item.relativePath}\n  ${item.message}`)
        .join('\n');
    const extra = zzxValidationIssues.length > 10
        ? `\n...e altri ${zzxValidationIssues.length - 10} problemi`
        : '';

    alert(
        `Attenzione: ${uniqueFiles} file ZZX richiedono un controllo del disegno.\n\n` +
        `${preview}${extra}`
    );
}

function renderRodsHTML(tubeType, lockedForTube, nestedRods) {
    const unlockedVisible = isUnlockedRodsVisible(tubeType);
    const unlockedCount = unlockedVisible ? nestedRods.length + 1 : 0;
    const totalShown = (lockedForTube?.length || 0) + unlockedCount;
    let html = `<div class="rod-section-heading">
        <h3 class="details-section-title">Visualizzazione Verghe (${totalShown} visibili)</h3>
        <div class="rod-section-actions">
            ${nestingDebugEnabled ? `<button class="action-button database-mini-button" data-action="debug-nesting-group" data-tube-type="${escapeAttr(tubeType)}">Debug nesting</button>` : ''}
            ${nestedRods.length && !nestingLoadingGroups.has(tubeType) ?
                `<button class="action-button database-mini-button" data-action="optimize-nesting-group" data-tube-type="${escapeAttr(tubeType)}" ${nestingAggressiveGroups.has(tubeType) ? 'disabled' : ''}>${nestingAggressiveGroups.has(tubeType) ? 'Ottimizzazione in corso...' : 'Ottimizza nesting'}</button>` : ''}
            <button class="action-button database-mini-button" data-action="toggle-unlocked-rods" data-tube-type="${escapeAttr(tubeType)}">${unlockedVisible ? 'Nascondi libere' : 'Mostra libere'}</button>
        </div>
    </div>`;
    if (nestingAggressiveGroups.has(tubeType)) {
        html += `<div class="nesting-group-status" data-nesting-progress-tube="${escapeAttr(tubeType)}">${escapeHtml(nestingProgressByTube.get(tubeType) || 'Ottimizzazione approfondita in corso...')}</div>`;
    }

    (lockedForTube || []).forEach((rod, index) => {
        html += renderSingleRodHTML({
            tubeType,
            rodId: rod.rodId,
            label: `Verga bloccata ${index + 1}`,
            kind: 'locked',
            segments: rod.segments || [],
            isLocked: true,
            isDone: !!rod.done
        });
    });

    if (!unlockedVisible) {
        return html;
    }

    nestedRods.forEach((rod, index) => {
        html += renderSingleRodHTML({
            tubeType,
            rodId: `unlocked-${slugify(tubeType)}-${index}`,
            label: `Verga libera ${index + 1}`,
            kind: 'unlocked',
            segments: rod.segments || [],
            isLocked: false,
            nestRod: rod
        });
    });

    html += renderSingleRodHTML({
        tubeType,
        rodId: `unlocked-${slugify(tubeType)}-empty`,
        label: 'Verga libera vuota',
        kind: 'unlocked',
        segments: [],
        isLocked: false,
        isEmptyPlaceholder: true
    });
    return html;
}

function getSegmentPreviewGeometry(segment) {
    const sourcePiece = findPieceById(segment?.sourceId);
    const part = sourcePiece?.tubePart;
    if (!part || !Array.isArray(part.ends) || part.ends.length < 2) return null;

    const profile = part.profile || {};
    const outsideHeight = Number(
        profile.outside_height ?? profile.outside_diameter ?? profile.outside_width
    );
    const partLength = Number(part.overall_length || segment.length || 0);
    if (!Number.isFinite(outsideHeight) || outsideHeight <= 0 || !Number.isFinite(partLength) || partLength <= 0) {
        return null;
    }

    const placement = segment.nestPlacement || {};
    const ends = [
        placement.end_a || part.ends[0],
        placement.end_b || part.ends[1],
    ];

    const readPlane = end => {
        if (!end) return null;
        if (Array.isArray(end.plane_z_equals_c_plus_ax_plus_by)) {
            const [c, sx, sv] = end.plane_z_equals_c_plus_ax_plus_by.map(Number);
            if ([c, sx, sv].every(Number.isFinite)) return { c, sx, sv };
        }
        const c = Number(end.c);
        const sx = Number(end.slope_x);
        const sv = Number(end.slope_vertical);
        if ([c, sx, sv].every(Number.isFinite)) return { c, sx, sv };
        return null;
    };

    const displayPlane = end => {
        const plane = readPlane(end);
        if (!plane) return null;

        // The bar preview is schematic: project an angled 3D end onto whichever
        // cross-section direction carries the strongest slope. This guarantees
        // that a real 45° cut remains visibly 45° instead of disappearing when
        // its slope happens to lie on the other tube face.
        const magnitude = Math.hypot(plane.sx, plane.sv);
        const dominant = Math.abs(plane.sv) >= Math.abs(plane.sx) ? plane.sv : plane.sx;
        const sign = dominant < 0 ? -1 : 1;
        return {
            ...plane,
            displaySlope: magnitude > 1e-9 ? sign * magnitude : 0,
        };
    };

    const a = displayPlane(ends[0]);
    const b = displayPlane(ends[1]);
    if (!a || !b) return null;

    const halfHeight = outsideHeight / 2;
    const aTop = a.c + a.displaySlope * halfHeight;
    const aBottom = a.c - a.displaySlope * halfHeight;
    const bTop = b.c + b.displaySlope * halfHeight;
    const bBottom = b.c - b.displaySlope * halfHeight;

    const pct = value => Math.max(0, Math.min(100, value / partLength * 100));
    const aTopPct = pct(aTop);
    const aBottomPct = pct(aBottom);
    const bTopPct = pct(bTop);
    const bBottomPct = pct(bBottom);

    const polygon = [
        `${aTopPct.toFixed(3)}% 0%`,
        `${bTopPct.toFixed(3)}% 0%`,
        `${bBottomPct.toFixed(3)}% 100%`,
        `${aBottomPct.toFixed(3)}% 100%`,
    ].join(', ');

    const signedAngleFor = plane => (
        Math.atan(plane.displaySlope) * 180 / Math.PI
    );

    return {
        polygon,
        leftAngle: Math.abs(signedAngleFor(a)),
        rightAngle: Math.abs(signedAngleFor(b)),
        leftTopPct: aTopPct,
        leftBottomPct: aBottomPct,
        rightTopPct: bTopPct,
        rightBottomPct: bBottomPct,
    };
}

function validOptimizedRodLayout(segments) {
    return (segments || []).every(segment => {
        const placement = segment?.nestPlacement;
        return placement
            && Number.isFinite(Number(placement.z_start))
            && Number.isFinite(Number(placement.z_end))
            && Number(placement.z_end) > Number(placement.z_start);
    });
}

function getRodUsedMm(segments, nestRod = null) {
    if (!segments?.length) return 0;
    const backendUsed = Number(nestRod?.used);
    if (nestRod && Number.isFinite(backendUsed)) return backendUsed;
    if (validOptimizedRodLayout(segments) && (segments || []).length) {
        return Math.max(...segments.map(segment => Number(segment.nestPlacement.z_end)));
    }
    return null; // Never mistake a sum of angled nominal lengths for rod usage.
}

function optimizedRodProgress(segments) {
    if (!validOptimizedRodLayout(segments)) return null;
    let endReached = 0;
    let left = 0;
    for (const segment of segments) {
        const end = Number(segment.nestPlacement.z_end);
        const increase = Math.max(0, end - endReached);
        if (!segment.done) left += increase;
        endReached = Math.max(endReached, end);
    }
    return { used: endReached, remaining: left };
}

function segmentLayoutMm(segments) {
    let cursor = 0;
    return (segments || []).map(segment => {
        const placement = segment?.nestPlacement || {};
        let start = Number(placement.z_start);
        let end = Number(placement.z_end);

        if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
            start = cursor;
            end = start + (Number(segment.length) || 0);
        }

        cursor = Math.max(cursor, end);
        return { segment, start, end };
    });
}

function formatRotationAttemptSummary(segment) {
    const placement = segment?.nestPlacement;
    if (!placement) return '';

    const selected = Number(placement.axial_rotation_degrees || 0);
    const reversed = !!placement.reversed_end_for_end;
    const candidates = Array.isArray(placement.rotation_candidates_degrees)
        ? placement.rotation_candidates_degrees
        : [];
    const normalAllowed = placement.candidate_normal_orientation !== false;
    const reversedAllowed = !!placement.candidate_reversed_orientation;

    const tried = candidates.length
        ? candidates.map(value => `${Number(value).toFixed(Number(value) % 1 ? 1 : 0)}°`).join('/')
        : '0°';
    const orientationText = reversedAllowed && normalAllowed
        ? ' + normale/ribaltato'
        : (reversedAllowed ? ' + ribaltato' : '');
    const selectedText = `R${selected.toFixed(selected % 1 ? 1 : 0)}°${reversed ? ' REV' : ''}`;

    return {
        tried: `${tried}${orientationText}`,
        selected: selectedText,
    };
}

function renderSingleRodHTML({ tubeType, rodId, label, kind, segments, isLocked, isDone, isEmptyPlaceholder, nestRod = null }) {
    const optimizedProgress = isLocked ? optimizedRodProgress(segments) : null;
    const totalUsed = getRodUsedMm(segments, nestRod);
    const usedPercent = totalUsed == null ? '—' : (totalUsed / nestingAllowedLengthMm() * 100).toFixed(1);
    const overfull = totalUsed != null && totalUsed > nestingAllowedLengthMm() + 1e-6;
    const formatMm = value => Number(value).toFixed(1).replace(/\\.0$/, '');
    const remainingLabel = !isLocked ? '' : optimizedProgress
        ? ` - Rimasto da tagliare ${formatMm(optimizedProgress.remaining)}/${formatMm(optimizedProgress.used)}mm (ottimizzati)`
        : ` - Da ricalcolare · ${(segments || []).filter(segment => !segment.done).length}/${(segments || []).length} pezzi`;
    const usedLabel = totalUsed == null
        ? 'Posizioni da ricalcolare'
        : `Usati ${totalUsed.toFixed(totalUsed % 1 ? 1 : 0)}mm (${usedPercent}%)`;
    const rodPieceIds = JSON.stringify((segments || []).map(segment => segment.sourceId || segment.id).filter(Boolean));
    const segmentKeys = JSON.stringify((segments || []).map(segment => segment.instanceKey).filter(Boolean));

    let html = `<div class="rod-entry ${kind}-rod${isDone ? ' rod-complete' : ''}${overfull ? ' rod-overfull' : ''}" data-rod-entry="${escapeAttr(rodId)}">
        <div class="rod-body">
            <p class="rod-label"><strong>${escapeHtml(label)}:</strong> ${usedLabel}${remainingLabel}${overfull ? ' - oltre ' + nestingAllowedLengthMm() + 'mm' : ''}</p>
            <div class="rod-bar" data-drop-zone="rod" data-rod-kind="${escapeAttr(kind)}" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}">
                <div class="rod-chuck-dead-zone" title="Ultimi 400mm: zona non tagliabile senza strategia di ribaltamento"></div>`;

    if (!segments || segments.length === 0) {
        html += `<div class="rod-empty-label">${isEmptyPlaceholder ? 'Trascina qui per sbloccare pezzi' : 'Vuota'}</div>`;
    } else {
        segmentLayoutMm(segments).forEach(({ segment, start, end }) => {
            html += renderRodSegmentHTML(segment, kind, rodId, tubeType, start, end);
        });
    }

    html += '</div>';
    if (nestingRotationVisualizationEnabled && segments && segments.length > 0) {
        const rotationItems = segments
            .map(segment => {
                const info = formatRotationAttemptSummary(segment);
                if (!info) return '';
                const labelText = String(segment.length ?? '?');
                return `<span class="rod-rotation-trace-item"><strong>${escapeHtml(labelText)}:</strong> prova ${escapeHtml(info.tried)} → ${escapeHtml(info.selected)}</span>`;
            })
            .filter(Boolean)
            .join('');
        if (rotationItems) {
            html += `<div class="rod-rotation-trace">${rotationItems}</div>`;
        }
    }
    html += `</div><div class="rod-actions">`;
    if (kind === 'locked') {
        const canExport = segments.length > 0 && segments.every(segment => !!segment.nestPlacement);
        const savedRod = getLockedRod(tubeType, rodId);
        const exportState = lockedRodExportStatus(savedRod);
        const previousExport = !!savedRod?.zzxExport?.path;
        if (canExport || previousExport) {
            const ready = exportState === 'ready';
            const outdated = exportState === 'stale';
            const busy = lockedRodExportInProgress.has(rodId);
            const title = ready
                ? 'ZZX creato: trascinalo su TubePro/TubesT. Shift+clic rigenera senza co-edge.'
                : outdated
                    ? 'ZZX non aggiornato: clicca per rigenerare e SOVRASCRIVERE il precedente. Shift+clic senza co-edge.'
                    : 'Crea ZZX annidato. Shift+clic: ignora co-edge.';
            html += `<button class="action-button zzx-export-button zzx-export-${exportState}" data-action="export-locked-rod-zzx" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" draggable="false" title="${escapeAttr(title)}"${busy || isDone ? ' disabled' : ''}>ZZX</button>`;
            if (outdated) {
                html += `<button class="action-button icon-button locked-rod-export-reset" data-action="restore-locked-rod-export-layout" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" title="Ripristina disposizione esportata, se i pezzi sono gli stessi">&#8634;</button>`;
            }
        } else {
            html += `<button class="action-button icon-button locked-rod-renest-button" data-action="nest-locked-rod" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" title="Ricalcola rotazioni e tagli comuni rispettando l'ordine manuale"${segments.length === 0 ? ' disabled' : ''}>&#8635;</button>`;
        }
        if (isDone && savedRod?.zzxExport?.path && !savedRod.zzxExport.archived) {
            html += `<button class="action-button" data-action="retry-locked-rod-archive" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" title="Sposta ZZX generato in Fatto">Archivia ZZX</button>`;
        }
        html += `<button class="action-button icon-button rod-lock-button rod-lock-locked" data-action="unlock-locked-rod" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" title="Sblocca verga">&#128274;</button>`;
        html += `<button class="action-button fatto-button ctrl-required" data-action="mark-locked-rod-fatto" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}"${isDone ? ' disabled' : ''}>Fatto</button>`;
    } else {
        const rodNumberMatch = String(label || '').match(/(\d+)$/);
        const rodNumber = rodNumberMatch ? Number(rodNumberMatch[1]) : null;
        if (nestingDebugEnabled && rodNumber && segments.length > 0) {
            html += `<button class="action-button icon-button" data-action="debug-nesting-rod" data-tube-type="${escapeAttr(tubeType)}" data-rod-number="${rodNumber}" title="Debug questa verga">&#128269;</button>`;
        }
        html += `<button class="action-button icon-button rod-lock-button rod-lock-unlocked" data-action="lock-unlocked-rod" data-tube-type="${escapeAttr(tubeType)}" data-segment-keys='${escapeAttr(segmentKeys)}' title="Blocca verga"${segments.length === 0 ? ' disabled' : ''}>&#128275;</button>`;
        html += `<button class="action-button fatto-button ctrl-required" data-action="mark-rod-fatto" data-rod-pieces='${escapeAttr(rodPieceIds)}'${segments.length === 0 ? ' disabled' : ''}>Fatto</button>`;
    }
    html += '</div></div>';
    return html;
}

function renderRodSegmentHTML(segment, kind, rodId, tubeType, startMm, endMm) {
    const leftPercent = Math.max(0, startMm / nestingAllowedLengthMm() * 100);
    const widthPercent = Math.max(0, (endMm - startMm) / nestingAllowedLengthMm() * 100);
    const filePath = segment.currentFilePath || segment.filePath || '';
    const doneClass = segment.done ? ' done' : '';
    const draggable = kind === 'locked' && segment.done ? 'false' : 'true';
    const preview = getSegmentPreviewGeometry(segment);
    const pieceColor = getColorForPiece(segment);
    const edgeColor = getEdgeColorForPiece(segment);
    const angleText = preview
        ? ` | tagli ${preview.leftAngle.toFixed(1)}° / ${preview.rightAngle.toFixed(1)}°`
        : '';
    const placement = segment.nestPlacement;
    const placementText = placement
        ? ` | Y ${Number(placement.z_start).toFixed(1)}→${Number(placement.z_end).toFixed(1)}`
        : '';
    const title = `${segment.length}mm - ${segment.fileName || ''}${angleText}${placementText}\nClick per aprire il file`;

    let html = `<div class="rod-segment${doneClass}" draggable="${draggable}" data-action="open-file-path" data-file-path="${escapeAttr(filePath)}" data-segment-key="${escapeAttr(segment.instanceKey)}" data-rod-kind="${escapeAttr(kind)}" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" style="left: ${leftPercent}%; width: ${widthPercent}%; --piece-edge-color: ${edgeColor};" title="${escapeAttr(title)}">`;

    if (preview) {
        html += `<div class="rod-segment-fill" style="background-color: ${pieceColor}; clip-path: polygon(${preview.polygon});"></div>`;
        html += '<svg class="rod-cut-overlay" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">';
        html += `<line class="rod-cut-edge" x1="${preview.leftTopPct.toFixed(4)}" y1="0" x2="${preview.leftBottomPct.toFixed(4)}" y2="100"></line>`;
        html += `<line class="rod-cut-edge" x1="${preview.rightTopPct.toFixed(4)}" y1="0" x2="${preview.rightBottomPct.toFixed(4)}" y2="100"></line>`;
        html += '</svg>';
    } else {
        html += `<div class="rod-segment-fill" style="background-color: ${pieceColor};"></div>`;
        html += '<svg class="rod-cut-overlay" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">';
        html += '<line class="rod-cut-edge" x1="0" y1="0" x2="0" y2="100"></line>';
        html += '<line class="rod-cut-edge" x1="100" y1="0" x2="100" y2="100"></line>';
        html += '</svg>';
    }

    html += `<span class="rod-segment-length">${escapeHtml(segment.length)}</span>`;

    if (nestingRotationVisualizationEnabled && placement) {
        const rotationInfo = formatRotationAttemptSummary(segment);
        if (rotationInfo) {
            html += `<span class="rod-rotation-selected" title="Rotazioni provate: ${escapeAttr(rotationInfo.tried)}">${escapeHtml(rotationInfo.selected)}</span>`;
        }
    }

    if (preview && widthPercent > 4) {
        const leftLabel = preview.leftAngle > 0.05 ? `${preview.leftAngle.toFixed(0)}°` : '';
        const rightLabel = preview.rightAngle > 0.05 ? `${preview.rightAngle.toFixed(0)}°` : '';
        if (leftLabel) html += `<span class="rod-cut-angle rod-cut-angle-left">${escapeHtml(leftLabel)}</span>`;
        if (rightLabel) html += `<span class="rod-cut-angle rod-cut-angle-right">${escapeHtml(rightLabel)}</span>`;
    }

    if (kind === 'locked' && !segment.done) {
        html += `<button class="segment-done-button fatto-button ctrl-required" data-action="mark-locked-segment-fatto" data-segment-key="${escapeAttr(segment.instanceKey)}" data-rod-id="${escapeAttr(rodId)}" data-tube-type="${escapeAttr(tubeType)}" title="Segna questo pezzo come fatto">&#10003;</button>`;
    }
    html += '</div>';
    return html;
}
function renderPieceListHTML(pieces, tubeType) {
    const gridId = `grid-${tubeType.replace(/[^a-zA-Z0-9]/g, '-')}`;
    const sortPref = uiPreferences.sorting[tubeType] || { key: 'mainFolder', dir: 'asc' };
    const columnWidths = uiPreferences.columnWidths[gridId] || '2fr 1fr 1fr 1fr 1fr 2fr';
    pieces.sort((a, b) => {
        let valA, valB;
        if (sortPref.key === 'daFare') {
            valA = daFareOverrides[a.filePath] !== undefined ? daFareOverrides[a.filePath] : a.quantityNeeded;
            valB = daFareOverrides[b.filePath] !== undefined ? daFareOverrides[b.filePath] : b.quantityNeeded;
        } else { valA = a[sortPref.key]; valB = b[sortPref.key]; }
        if (typeof valA === 'string') { return sortPref.dir === 'asc' ? valA.localeCompare(valB) : valB.localeCompare(valA); } 
        else { return sortPref.dir === 'asc' ? valA - valB : valB - valA; }
    });
    const headers = [
        { key: 'mainFolder', label: 'Cartella Prodotto' }, { key: 'length', label: 'Lunghezza' },
        { key: 'totalQuantity', label: 'Quantità Totale' }, { key: 'completedQuantity', label: 'Quantità Fatta' },
        { key: 'daFare', label: 'Da Fare (Editabile)' }, { key: 'actions', label: 'Azioni' }
    ];
    let html = `<h3 class="details-section-title">Elenco Pezzi</h3><div id="${gridId}" class="piece-list" style="grid-template-columns: ${columnWidths};">`;
    headers.forEach((header, index) => {
        const sortArrow = header.key === sortPref.key ? (sortPref.dir === 'asc' ? '▲' : '▼') : '';
        const resizeHandle = index < headers.length - 1 ? `<div class="resize-handle" data-grid-id="${gridId}" data-column-index="${index}"></div>` : '';
        html += `<div class="piece-list-header" data-sort-key="${header.key}" data-tube-type="${tubeType}">${header.label} <span class="sort-arrow">${sortArrow}</span>${resizeHandle}</div>`;
    });
    pieces.forEach(piece => {
        const daFareValue = daFareOverrides[piece.filePath] !== undefined ? daFareOverrides[piece.filePath] : piece.quantityNeeded;
        html += `<div class="piece-item" data-piece-id="${piece.id}">
                    <div>${piece.mainFolder}</div>
                    <div>L${piece.length}</div>
                    <div>${piece.totalQuantity} pz</div>
                    <div><input type="number" class="quantity-input" value="${piece.completedQuantity}" min="0" data-piece-id="${piece.id}" onchange="handleQuantityChange(this)"></div>
                    <div><input type="number" class="dafare-input" value="${daFareValue}" min="0" data-filepath="${piece.filePath}" onchange="handleDaFareChange(this)"></div>
                    <div><button class="action-button" data-action="open-folder" data-piece-id="${piece.id}">Apri</button><button class="action-button fatto-button ctrl-required" data-action="mark-fatto" data-piece-id="${piece.id}">Fatto</button></div>
                 </div>`;
    });
    html += `</div>`;
    return html;
}
function renderHistory(historyData) {
    const startDate = startDateInput.value ? new Date(startDateInput.value) : null;
    const endDate = endDateInput.value ? new Date(endDateInput.value) : null;
    if(startDate) startDate.setHours(0, 0, 0, 0);
    if(endDate) endDate.setHours(23, 59, 59, 999);
    const filteredData = historyData.filter(rod => {
        const completionDate = new Date(rod.completionDate);
        if (startDate && completionDate < startDate) return false;
        if (endDate && completionDate > endDate) return false;
        return true;
    });
    if (filteredData.length === 0) {
        historyList.innerHTML = '<p>No completed items found for the selected period.</p>';
        return;
    }
    const groupedByTube = filteredData.reduce((acc, rod) => {
        (acc[rod.tubeType] = acc[rod.tubeType] || []).push(rod);
        return acc;
    }, {});
    let html = '';
    Object.keys(groupedByTube).sort().forEach(tubeType => {
        const isExpanded = expandedState[tubeType] || false;
        const headerText = isExpanded ? `▼ ${tubeType}` : `► ${tubeType}`;
        const styledHeaderText = headerText.replace(/316/g, '<span class="material-316">316</span>');
        html += `<div class="tube-group"><div class="tube-header" data-tube-type="${tubeType}">${styledHeaderText}</div><div class="tube-details" style="display: ${isExpanded ? 'block' : 'none'};">`;
        groupedByTube[tubeType].sort((a, b) => new Date(b.completionDate) - new Date(a.completionDate));
        groupedByTube[tubeType].forEach(rod => {
            const completionDate = new Date(rod.completionDate);
            const dateStr = completionDate.toLocaleDateString('it-IT', { day: '2-digit', month: 'long', year: 'numeric' });
            const timeStr = completionDate.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
            html += `<div class="history-rod-entry" data-rod-id="${rod.rodId}"><input type="checkbox" class="history-checkbox" data-rod-id="${rod.rodId}"><div style="flex-grow: 1;"><p style="margin: 0 0 5px 0;"><strong>Completato il:</strong> ${dateStr} alle ${timeStr}</p><div class="history-rod-bar">`;
            rod.pieces.forEach(piece => {
                const segmentWidth = (piece.length / 6000) * 100;
                html += `<div class="rod-segment" data-action="open-folder" data-piece-id="${piece.id}" data-file-path="${escapeAttr(piece.filePath || '')}" style="width: ${segmentWidth}%; background-color: ${getColorForPiece(piece)};" title="${piece.length}mm - ${piece.fileName}\n(Double-click to open folder)">${piece.length}</div>`;
            });
            html += `</div></div><button class="action-button annulla-btn" data-action="undo-history-item" data-rod-id="${rod.rodId}">Annulla</button><button class="action-button remove-btn" data-action="remove-history-item" data-rod-id="${rod.rodId}">Rimuovi</button></div>`;
        });
        html += `</div></div>`;
    });
    historyList.innerHTML = html;
    lastCheckedCheckbox = null;
}


// Optimize poses inside one manually arranged locked rod without reordering pieces.
const lockedRodNestInProgress = new Set();
async function nestLockedRodInPlace(tubeType, rodId) {
    const rod = getLockedRod(tubeType, rodId);
    if (!rod || !rod.segments?.length || lockedRodNestInProgress.has(rodId)) return;

    const pieceSources = {};
    const segments = rod.segments.map(segment => {
        const source = findPieceById(segment.sourceId);
        pieceSources[segment.sourceId] = {
            sourceId: segment.sourceId,
            tubePart: source?.tubePart || null,
            filePath: source?.filePath || segment.filePath || '',
            fileName: source?.fileName || segment.fileName || ''
        };
        return {
            instanceKey: segment.instanceKey,
            sourceId: segment.sourceId,
            length: segment.length
        };
    });
    const snapshot = segments.map(segment => segment.instanceKey).join('\\u001f');
    lockedRodNestInProgress.add(rodId);
    try {
        const response = await window.pywebview.api.nest_locked_rod_sequence({
            tubeType, rodId, rodLength: 6000, segments, sources: pieceSources
        });
        if (response?.status !== 'success') {
            alert(response?.message || 'Nesting della verga bloccata non riuscito.');
            return;
        }
        const currentRod = getLockedRod(tubeType, rodId);
        if (!currentRod ||
            currentRod.segments.map(segment => segment.instanceKey).join('\\u001f') !== snapshot) {
            alert('La composizione della verga è cambiata durante il calcolo. Riprova.');
            return;
        }
        const placements = response.rod?.placements || [];
        if (placements.length !== currentRod.segments.length ||
            placements.some((placement, index) =>
                placement.instance_key !== currentRod.segments[index].instanceKey)) {
            alert('Errore: il backend ha restituito un ordine di pezzi differente.');
            return;
        }
        currentRod.segments.forEach((segment, index) => {
            segment.nestPlacement = placements[index];
        });
        await saveUiState();
        renderUI();
        return true;
    } catch (error) {
        console.error('Locked rod nesting failed:', error);
        alert('Errore durante il nesting della verga bloccata.');
    } finally {
        lockedRodNestInProgress.delete(rodId);
    }
}

// --- Event Handlers & Actions ---
function restoreLockedRodExportLayout(tubeType, rodId) {
    const rod = getLockedRod(tubeType, rodId);
    const snapshot = rod?.zzxExport?.layoutSnapshot;
    if (!rod || !Array.isArray(snapshot)) return;
    if (lockedRodExportInProgress.has(rodId) || rod.done) return;

    const current = new Map(rod.segments.map(item => [item.instanceKey, item]));
    if (
        current.size !== snapshot.length
        || snapshot.some(item =>
            !current.has(item.instanceKey)
            || (current.get(item.instanceKey).currentFilePath
                || current.get(item.instanceKey).filePath || '') !== item.filePath
        )
    ) {
        alert(
            'I pezzi o i loro file sono cambiati. Impossibile ripristinare ' +
            'la disposizione precedente senza alterare la composizione della verga. ' +
            'Clicca ZZX giallo per generarne una nuova.'
        );
        return;
    }
    // Restore exactly the prior piece order and geometry, never insert/remove
    // parts from another rod. Existing generated ZZX is not touched.
    rod.segments = snapshot.map(item => ({
        ...current.get(item.instanceKey),
        nestPlacement: structuredClone(item.nestPlacement),
    }));
    saveUiState();
    renderUI();
}

function handleLockedZzxPointerDown(event) {
    const target = event.target?.closest?.('.zzx-export-button');
    if (!target) return;
    traceZzxDrag('button_pointerdown', {
        rodId: target.dataset.rodId, targetClass: target.className,
        button: event.button, pointerType: event.pointerType,
        shiftKey: event.shiftKey
    });
    // Shift+click remains a deliberate no-coedge ZZX re-export.
    if (event.button !== 0 || event.pointerType !== 'mouse' || event.shiftKey) {
        traceZzxDrag('pointerdown_ignored', {
            rodId: target.dataset.rodId, reason: 'button_pointer_or_shift'
        });
        return;
    }
    const button = event.target.closest('.zzx-export-ready:not(:disabled)');
    if (!button) {
        traceZzxDrag('pointerdown_ignored', {
            rodId: target.dataset.rodId, reason: 'not_ready_or_disabled'
        });
        return;
    }
    const rod = getLockedRod(button.dataset.tubeType, button.dataset.rodId);
    const exportStatus = lockedRodExportStatus(rod);
    if (!rod || exportStatus !== 'ready') {
        traceZzxDrag('pointerdown_ignored', {
            rodId: button.dataset.rodId, reason: 'no_rod_or_export_stale',
            exportStatus
        });
        return;
    }

    // Prevent Chromium from claiming the gesture as an HTML drag or click.
    // WinForms DoDragDrop will manage the real OS cursor and drop target.
    event.preventDefault();
    event.stopPropagation();
    traceZzxDrag('native_request_scheduled', {
        rodId: rod.rodId, exportStatus, path: rod.zzxExport.path,
        apiAvailable: typeof window.pywebview?.api?.drag_locked_rod_export === 'function'
    });
    void requestLockedZzxNativeDrag({
        rodId: rod.rodId,
        tubeType: button.dataset.tubeType,
        path: rod.zzxExport.path,
    });
}

async function requestLockedZzxNativeDrag(gesture) {
    traceZzxDrag('request_enter', {
        rodId: gesture.rodId, path: gesture.path
    });
    const rod = getLockedRod(gesture.tubeType, gesture.rodId);
    if (
        !rod || lockedRodExportStatus(rod) !== 'ready' ||
        rod.zzxExport?.path !== gesture.path
    ) {
        traceZzxDrag('request_aborted', {
            rodId: gesture.rodId, reason: 'rod_missing_stale_or_path_changed',
            exportStatus: lockedRodExportStatus(rod)
        });
        return;
    }
    try {
        traceZzxDrag('bridge_call_before', {rodId: gesture.rodId});
        const response = await window.pywebview.api.drag_locked_rod_export({
            rodId: gesture.rodId,
            path: gesture.path,
        });
        traceZzxDrag('bridge_call_after', {
            rodId: gesture.rodId, responseStatus: response?.status,
            reason: response?.reason, backend: response?.backend,
            effect: response?.effect, error: response?.message
        });
        if (response?.status === 'cancelled') {
            const reason = response.reason || 'cancelled';
            console.info('[TubeNest ZZX drag] Cancelled:', response);
            // Give the operator a useful diagnosis without showing
            // repetitive popups for a normal click or pressing Escape.
            if (reason === 'mouse_released_before_start' &&
                lastZzxDragFailureReason !== reason) {
                lastZzxDragFailureReason = reason;
                alert('Il pulsante del mouse era già stato rilasciato prima che ' +
                    'Windows iniziasse il trascinamento del ZZX.\n' +
                    'Il file non è stato consegnato al programma di taglio.');
            } else if (reason === 'drop_rejected_or_cancelled' &&
                       lastZzxDragFailureReason !== reason) {
                lastZzxDragFailureReason = reason;
                alert('Windows ha terminato il trascinamento senza un FileDrop ' +
                    'accettato (effect=0). Se hai rilasciato il file in TubePro/TubesT, ' +
                    'verifica che entrambe le applicazioni abbiano lo stesso livello ' +
                    'di privilegi (amministratore / utente normale).');
            }
            return;
        }
        if (response?.status === 'success') {
            lastZzxDragFailureReason = null;
            return;
        }
        if (response?.status !== 'success') {
            alert(
                (response?.message || 'Impossibile trascinare il file ZZX.') +
                '\nAlternativa: trascina il file dalla cartella di export in Esplora file.'
            );
        }
    } catch (error) {
        traceZzxDrag('bridge_exception', {
            rodId: gesture.rodId, error: String(error)
        });
        console.error('Native ZZX file drag failed:', error);
        alert(
            'Trascinamento file non disponibile in questa sessione. ' +
            'Usa Esplora file per importare il ZZX.'
        );
    }
}

async function exportLockedRodZzx(tubeType, rodId, { ignoreCommonLines = false } = {}) {
    let rod = getLockedRod(tubeType, rodId);
    if (!rod || !(rod.segments || []).length || rod.done) {
        alert('Verga bloccata non trovata, vuota o già completata.');
        return;
    }
    if (lockedRodExportInProgress.has(rodId)) return;
    if (lockedRodExportStatus(rod) === 'ready' && !ignoreCommonLines) {
        // A ready (green) button is an OS file-drag source, not a way to
        // generate many duplicates. Shift+click deliberately re-exports.
        return;
    }
    lockedRodExportInProgress.add(rodId);
    renderUI();
    try {
        if (rod.segments.some(segment => !segment.nestPlacement)) {
            const success = await nestLockedRodInPlace(tubeType, rodId);
            if (!success) return;
            rod = getLockedRod(tubeType, rodId);
        }

        const signature = lockedRodExportSignature(rod);
        const snapshot = lockedRodExportSnapshot(rod);
        const segments = (rod.segments || []).map(segment => {
            const sourcePiece = findPieceById(segment.sourceId);
            return {
                instanceKey: segment.instanceKey,
                filePath: segment.currentFilePath || segment.filePath || sourcePiece?.filePath || '',
                fileName: segment.fileName || sourcePiece?.fileName || '',
                mainFolder: segment.mainFolder || sourcePiece?.mainFolder || '',
                length: segment.length ?? sourcePiece?.length ?? null,
                segmentHandle: segment.segmentHandle ?? sourcePiece?.tubePart?.segment_handle ?? null,
                nestPlacement: structuredClone(segment.nestPlacement),
            };
        });

        const response = await window.pywebview.api.export_locked_rod_zzx({
            tubeType, rodId, rodLength: 6000,
            ignoreCommonLines: !!ignoreCommonLines,
            // The backend verifies this path is a generated ZZX of this
            // exact rod inside the configured export folder.
            existingExportPath: rod.zzxExport?.archived ? null : rod.zzxExport?.path || null,
            segments,
        });
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Esportazione ZZX non riuscita.');
            return;
        }
        const currentRod = getLockedRod(tubeType, rodId);
        if (!currentRod) {
            alert('ZZX generato, ma la verga non è più presente. File: ' + response.path);
            return;
        }
        currentRod.zzxExport = {
            path: response.path,
            signature,
            layoutSnapshot: snapshot,
            ignoreCommonLines: !!ignoreCommonLines || !!response.commonLineGapMode,
            archived: false,
        };
        await saveUiState();
        renderUI();
        if (Array.isArray(response.warnings) && response.warnings.length) {
            console.warn('ZZX export warnings:', response.warnings);
        }
        if (lockedRodExportStatus(currentRod) !== 'ready') {
            alert(
                'Il ZZX è stato esportato ma la verga è cambiata nel frattempo. ' +
                'Il pulsante resta giallo finché non viene rigenerato.'
            );
        } else if (response.commonLineGapMode) {
            const reason = response.commonLineFallback
                ? 'I tagli comuni non coincidono: esportazione riposizionata senza co-edge.'
                : 'Modalità Shift+ZZX: esportazione senza co-edge.';
            alert(
                reason + '\nMargine: ' + response.gapUsedMm +
                ' mm\nVerifica la disposizione in TubePro/TubesT.\nFile: ' + response.path
            );
        }
    } catch (error) {
        console.error('Locked rod ZZX export failed:', error);
        alert('Errore durante l’esportazione ZZX della verga.');
    } finally {
        lockedRodExportInProgress.delete(rodId);
        renderUI();
    }
}

async function handleContainerClick(event) {
    const target = event.target;
    const actionTarget = target.closest('[data-action]');
    const headerTarget = target.closest('.tube-header');
    if (headerTarget && !actionTarget) {
        const tubeType = headerTarget.dataset.tubeType;
        expandedState[tubeType] = !expandedState[tubeType];
        renderUI();
        return;
    }
    if (target.classList.contains('piece-list-header')) {
        const sortKey = target.dataset.sortKey;
        const tubeType = target.dataset.tubeType;
        if (sortKey && sortKey !== 'actions') {
            const currentSort = uiPreferences.sorting[tubeType] || {};
            if (currentSort.key === sortKey) {
                currentSort.dir = currentSort.dir === 'asc' ? 'desc' : 'asc';
            } else {
                currentSort.key = sortKey;
                currentSort.dir = 'asc';
            }
            uiPreferences.sorting[tubeType] = currentSort;
            saveUiState();
            renderUI();
        }
        return;
    }
    const action = actionTarget?.dataset.action;
    if (action) {
        if ((action === 'mark-fatto' || action === 'mark-rod-fatto' || action === 'mark-locked-rod-fatto' || action === 'mark-locked-segment-fatto') && !isCtrlPressed) {
            console.log("Ctrl+Click required for 'fatto' action.");
            return;
        }
        const pieceId = actionTarget.dataset.pieceId;
        switch (action) {
            case 'open-folder': if (pieceId) openFolder(pieceId); break;
            case 'open-file-path': if (actionTarget.dataset.filePath) openFilePath(actionTarget.dataset.filePath); break;
            case 'open-igs-file': if (actionTarget.dataset.filePath) openFilePath(actionTarget.dataset.filePath); break;
            case 'convert-missing-igs':
                if (actionTarget.dataset.filePath) await convertMissingIgsEntries([actionTarget.dataset.filePath]);
                break;
            case 'convert-all-missing-igs':
                await convertMissingIgsEntries();
                break;
            case 'open-zzx-validation-file': if (actionTarget.dataset.filePath) openFilePath(actionTarget.dataset.filePath); break;
            case 'search-tube-location':
                await showTubeLocation(actionTarget.dataset.tubeType);
                break;
            case 'mark-fatto': if (pieceId) markFatto(pieceId); break;
            case 'mark-rod-fatto':
                const rodPieces = JSON.parse(actionTarget.dataset.rodPieces || '[]');
                markRodFatto(rodPieces);
                break;
            case 'lock-unlocked-rod':
                lockUnlockedRod(actionTarget.dataset.tubeType, JSON.parse(actionTarget.dataset.segmentKeys || '[]'));
                break;
            case 'unlock-locked-rod':
                unlockLockedRod(actionTarget.dataset.tubeType, actionTarget.dataset.rodId);
                break;
            case 'nest-locked-rod':
                await nestLockedRodInPlace(actionTarget.dataset.tubeType, actionTarget.dataset.rodId);
                break;
            case 'export-locked-rod-zzx':
                await exportLockedRodZzx(
                    actionTarget.dataset.tubeType,
                    actionTarget.dataset.rodId,
                    { ignoreCommonLines: !!event.shiftKey }
                );
                break;
            case 'restore-locked-rod-export-layout':
                restoreLockedRodExportLayout(
                    actionTarget.dataset.tubeType, actionTarget.dataset.rodId,
                );
                break;
            case 'retry-locked-rod-archive': {
                const completeRod = getLockedRod(
                    actionTarget.dataset.tubeType, actionTarget.dataset.rodId
                );
                if (completeRod) {
                    await finalizeLockedRodIfDone(completeRod);
                    await saveUiState();
                    renderUI();
                }
                break;
            }
            case 'mark-locked-rod-fatto':
                await markLockedRodFatto(actionTarget.dataset.tubeType, actionTarget.dataset.rodId);
                break;
            case 'mark-locked-segment-fatto':
                await markLockedSegmentFatto(actionTarget.dataset.tubeType, actionTarget.dataset.rodId, actionTarget.dataset.segmentKey);
                break;
            case 'optimize-nesting-group':
                await optimizeGroupNesting(actionTarget.dataset.tubeType);
                break;
            case 'debug-nesting-group':
                await debugNestingGroup(actionTarget.dataset.tubeType);
                break;
            case 'debug-nesting-rod':
                await debugNestingGroup(
                    actionTarget.dataset.tubeType,
                    Number(actionTarget.dataset.rodNumber)
                );
                break;
            case 'toggle-unlocked-rods':
                toggleUnlockedRodsForTube(actionTarget.dataset.tubeType);
                break;
            case 'clear-nesting-cache':
                await clearCachedNestings();
                break;
            case 'toggle-all-unlocked-rods':
                toggleAllUnlockedRods();
                break;
            case 'lock-all-rods':
                await lockAllUnlockedRods();
                break;
            case 'unlock-all-rods':
                unlockAllLockedRods();
                break;
        }
    }
}
function handleContainerDblClick(event) {
    const target = event.target.closest('.rod-segment');
    if (!target) return;
    if (target.classList.contains('rod-segment') && target.dataset.action === 'open-folder') {
        if (target.dataset.pieceId) openFolder(target.dataset.pieceId);
    }
    if (target.classList.contains('rod-segment') && target.dataset.action === 'open-file-path') {
        if (target.dataset.filePath) openFilePath(target.dataset.filePath);
    }
}
function handleHistoryContainerClick(event) {
    const target = event.target;
    if (target.classList.contains('tube-header')) {
        const tubeType = target.dataset.tubeType;
        expandedState[tubeType] = !expandedState[tubeType];
        showHistoryView();
        return;
    }
    const action = target.dataset.action;
    if (action) {
        const rodId = target.dataset.rodId;
        switch (action) {
            case 'remove-history-item': removeHistoryItems([rodId]); break;
            case 'undo-history-item': undoHistoryItem(rodId); break;
        }
    }
    if (target.classList.contains('history-checkbox')) {
        if (event.shiftKey && lastCheckedCheckbox) {
            const checkboxes = Array.from(historyList.querySelectorAll('.history-checkbox'));
            const start = checkboxes.indexOf(lastCheckedCheckbox);
            const end = checkboxes.indexOf(target);
            checkboxes.slice(Math.min(start, end), Math.max(start, end) + 1).forEach(cb => cb.checked = target.checked);
        }
        lastCheckedCheckbox = target;
    }
}
async function openFolder(pieceId) {
    try { await window.pywebview.api.open_folder_by_id(pieceId); } 
    catch (e) { console.error("Error calling open_folder_by_id:", e); }
}
async function openFilePath(filePath) {
    try {
        const response = await window.pywebview.api.open_file_path(filePath);
        if (response && response.status === 'error') {
            alert(`Errore: ${response.message}`);
        }
    } catch (e) {
        console.error("Error calling open_file_path:", e);
        alert("Errore durante l'apertura del file IGS.");
    }
}
async function showTubeLocation(tubeType) {
    if (!tubeType) return;
    try {
        const response = await window.pywebview.api.search_tube_inventory_by_type(tubeType);
        if (response && response.text) {
            openSearchModal(response.text);
        } else {
            alert(response?.message || 'Errore durante la ricerca in inventario.');
        }
    } catch (error) {
        console.error('Error searching tube locations:', error);
        alert('Errore durante la ricerca in inventario.');
    }
}
async function markFatto(pieceId) {
    const piece = findPieceById(pieceId);
    if (!piece) return;
    try {
        const response = await window.pywebview.api.process_quantity_update_by_id(piece.id, piece.totalQuantity);
        if (response.status === 'success') {
            delete daFareOverrides[piece.filePath];
            await saveUiState();
            if (response.popup_message) alert(response.popup_message);
            loadTubeData();
        } else { alert(`Errore: ${response.message}`); }
    } catch (e) { console.error("Error in markFatto:", e); }
}
async function markRodFatto(pieceIds) {
    try {
        const response = await window.pywebview.api.mark_rod_fatto_by_ids(pieceIds);
        if (response.status === 'success') {
            for (const pieceId of pieceIds) {
                const piece = findPieceById(pieceId);
                if (piece) { delete daFareOverrides[piece.filePath]; }
            }
            await saveUiState();
            if (response.popup_message) alert(response.popup_message);
            loadTubeData();
        } else { alert(`Errore durante l'operazione: ${response.message}`); }
    } catch (e) {
        console.error("Error calling mark_rod_fatto_by_ids:", e);
        alert("Si è verificato un errore critico. Controlla la console.");
    }
}
async function handleDaFareChange(input) {
    const filePath = input.dataset.filepath;
    const newDaFare = Math.max(0, parseInt(input.value, 10));
    daFareOverrides[filePath] = newDaFare;
    await saveUiState();
    await renderUI();
}
async function handleQuantityChange(input) {
    const pieceId = input.dataset.pieceId;
    const newCompletedCount = parseInt(input.value, 10);
    try {
        const response = await window.pywebview.api.process_quantity_update_by_id(pieceId, newCompletedCount);
        if (response.status === 'success') {
            if (response.popup_message) alert(response.popup_message);
            loadTubeData();
        } else {
            alert(`Errore: ${response.message}`);
            loadTubeData(); // Revert visual changes on error
        }
    } catch(e) { console.error("Error calling process_quantity_update_by_id:", e); }
}
async function removeSelectedHistory() {
    const selectedIds = Array.from(historyList.querySelectorAll('.history-checkbox:checked')).map(cb => cb.dataset.rodId);
    if (selectedIds.length === 0) { alert("Nessun elemento selezionato da rimuovere."); return; }
    removeHistoryItems(selectedIds);
}
async function removeAllHistory() {
    const allIds = Array.from(historyList.querySelectorAll('.history-rod-entry')).map(entry => entry.dataset.rodId);
    if (allIds.length === 0) { alert("Nessun elemento nella vista corrente da rimuovere."); return; }
    removeHistoryItems(allIds);
}
async function removeHistoryItems(rodIds) {
    if (!confirm(`Sei sicuro di voler rimuovere ${rodIds.length} elementi dalla cronologia? Questa azione è permanente.`)) return;
    try {
        await window.pywebview.api.remove_history_items(rodIds);
        showHistoryView();
    } catch(e) { alert("Errore durante la rimozione."); console.error(e); }
}
async function undoHistoryItem(rodId) {
    if (!confirm(`Sei sicuro di voler annullare questa verga? I file verranno ripristinati e la voce verrà rimossa dalla cronologia.`)) return;
    try {
        const response = await window.pywebview.api.undo_rod_by_id(rodId);
        if (response.status === 'success') {
            await showHistoryView();
            await loadTubeData();
        } else {
            alert(`Errore durante l'annullamento: ${response.message}`);
        }
    } catch(e) {
        alert("Errore critico durante l'operazione di annullamento.");
        console.error(e);
    }
}


// --- Guarded Buttons & Column Resizing ---
function updateFattoButtonStates() {
    updateGuardedButtonStates();
}
function isCtrlShiftActive() {
    return isCtrlPressed && isShiftPressed;
}
function updateGuardedButtonStates() {
    const buttons = document.querySelectorAll('.fatto-button.ctrl-required');
    buttons.forEach(btn => {
        if (isCtrlPressed && !btn.disabled) {
            btn.classList.add('ctrl-active');
            btn.title = '';
        } else {
            btn.classList.remove('ctrl-active');
            btn.title = 'Cliccare tenendo premuto il tasto Ctrl.';
        }
    });

    const dangerButtons = document.querySelectorAll('.ctrl-shift-required');
    dangerButtons.forEach(btn => {
        if (isCtrlShiftActive() && !btn.disabled) {
            btn.classList.add('ctrl-shift-active');
            btn.title = '';
        } else {
            btn.classList.remove('ctrl-shift-active');
            btn.title = 'Tenere premuti Ctrl + Shift per abilitare.';
        }
    });
}
let startX, startWidths, gridElement, columnIndex;
function handleResizeMouseDown(e) {
    if (e.target.classList.contains('resize-handle')) {
        gridElement = document.getElementById(e.target.dataset.gridId);
        startX = e.pageX;
        columnIndex = parseInt(e.target.dataset.columnIndex, 10);
        const gridComputedStyle = window.getComputedStyle(gridElement);
        const gridColumnValues = gridComputedStyle.getPropertyValue('grid-template-columns').split(' ');
        startWidths = gridColumnValues.map(val => parseFloat(val));
        document.addEventListener('mousemove', handleResizeMouseMove);
        document.addEventListener('mouseup', handleResizeMouseUp);
        e.preventDefault();
    }
}
function handleResizeMouseMove(e) {
    if (!gridElement) return;
    const dx = e.pageX - startX;
    const newWidths = [...startWidths];
    newWidths[columnIndex] += dx;
    gridElement.style.gridTemplateColumns = newWidths.map(w => `${w}px`).join(' ');
}
async function handleResizeMouseUp() {
    if (gridElement) {
        const gridId = gridElement.id;
        uiPreferences.columnWidths[gridId] = gridElement.style.gridTemplateColumns;
        await saveUiState();
    }
    document.removeEventListener('mousemove', handleResizeMouseMove);
    document.removeEventListener('mouseup', handleResizeMouseUp);
    gridElement = null;
}


// --- Locked Rod State & Dragging ---
function tubeGroupSizeKey(name) {
    // Match rectangular/square WxH and round ØD profiles numerically.
    const text = String(name || '').replace(/,/g, '.');
    const square = text.match(/(\\d+(?:\\.\\d+)?)\\s*[x×]\\s*(\\d+(?:\\.\\d+)?)/i);
    const round = text.match(/[Ø⌀]\\s*(\\d+(?:\\.\\d+)?)/i);
    if (square) {
        const width = Number(square[1]), height = Number(square[2]);
        return [width * height, Math.max(width, height), Math.min(width, height)];
    }
    if (round) {
        const diameter = Number(round[1]);
        return [Math.PI * diameter * diameter / 4, diameter, diameter];
    }
    return [Number.POSITIVE_INFINITY, Number.POSITIVE_INFINITY, Number.POSITIVE_INFINITY];
}

function sortTubeGroups(groups) {
    const mode = uiPreferences.tubeGroupSort || 'name-asc';
    const quantity = group => (group.pieces || []).reduce((total, piece) => {
        const count = daFareOverrides[piece.filePath] !== undefined
            ? daFareOverrides[piece.filePath] : piece.quantityNeeded;
        return total + Math.max(0, Number.parseInt(count, 10) || 0);
    }, 0);
    const length = group => (group.pieces || []).reduce((total, piece) => {
        const count = daFareOverrides[piece.filePath] !== undefined
            ? daFareOverrides[piece.filePath] : piece.quantityNeeded;
        return total + Math.max(0, Number.parseInt(count, 10) || 0) * (Number(piece.length) || 0);
    }, 0);
    const cache = new Map(groups.map(group => [group, {
        pieces: quantity(group),
        length: length(group),
        locked: (lockedRods[group.tubeType] || []).length,
        size: tubeGroupSizeKey(group.tubeType),
    }]));
    const byName = (a, b) => String(a.tubeType || '').localeCompare(String(b.tubeType || ''), 'it', {numeric:true});
    return [...groups].sort((a, b) => {
        const x = cache.get(a), y = cache.get(b);
        let result = 0;
        if (mode.startsWith('size-')) {
            for (let i = 0; i < 3 && !result; i++) result = x.size[i] - y.size[i];
        } else if (mode.startsWith('pieces-')) result = x.pieces - y.pieces;
        else if (mode.startsWith('length-')) result = x.length - y.length;
        else if (mode === 'locked-desc') result = y.locked - x.locked;
        else if (mode === 'name-desc') result = -byName(a, b);
        if (mode.endsWith('-desc') && mode !== 'name-desc' && mode !== 'locked-desc') result = -result;
        return result || byName(a, b);
    });
}

async function clearCachedNestings() {
    if (!confirm('Svuotare la cache dei nesting e ricalcolare le verghe libere? Le verghe bloccate e la cronologia rimarranno intatte.')) return;
    try {
        const response = await window.pywebview.api.clear_nesting_result_cache();
        if (response?.status !== 'success') {
            throw new Error(response?.message || 'Impossibile svuotare la cache.');
        }
        nestingCacheResetEpoch++;
        nestingLoadingGroups.clear();
        nestingActiveGenerationByTube.clear();
        invalidateNestingCache();
        await saveUiState();
        await renderUI();
    } catch (error) {
        console.error('[TubeNest CACHE] Reset failed', error);
        alert(error?.message || 'Errore durante lo svuotamento della cache.');
    }
}

function nestingAllowedLengthMm() {
    return 6000 + Math.max(0, Math.min(50, Number(nestingRodToleranceMm) || 0));
}

function renderNestingGlobalControls() {
    const allVisible = uiPreferences.showUnlockedRodsDefault !== false;
    return `<div class="nesting-global-controls">
        <button class="action-button" data-action="toggle-all-unlocked-rods">${allVisible ? 'Nascondi tutte le verghe libere' : 'Mostra tutte le verghe libere'}</button>
        <button class="action-button" data-action="lock-all-rods">Blocca tutte le verghe</button>
        <button class="action-button" data-action="unlock-all-rods">Sblocca tutte le verghe</button>
        <button class="action-button" data-action="clear-nesting-cache" title="Cancella nesting salvati e ricalcola le verghe libere, senza toccare quelle bloccate">Ricalcola nesting (svuota cache)</button>
        <label class="tube-group-sort-label" for="tube-group-sort">Ordina tubi:</label>
        <select id="tube-group-sort" class="tube-group-sort-select" aria-label="Ordina gruppi tubi">
            ${[['name-asc','Nome A-Z'],['name-desc','Nome Z-A'],['size-asc','Dimensione crescente'],['size-desc','Dimensione decrescente'],['pieces-desc','Pezzi da tagliare: più prima'],['pieces-asc','Pezzi da tagliare: meno prima'],['length-desc','Metri da tagliare: più prima'],['length-asc','Metri da tagliare: meno prima'],['locked-desc','Verghe bloccate: più prima']].map(([value,label]) => `<option value="${value}"${(uiPreferences.tubeGroupSort || 'name-asc') === value ? ' selected' : ''}>${label}</option>`).join('')}
        </select>
    </div>`;
}
function sanitizeLockedRods(raw) {
    const cleaned = {};
    Object.entries(raw || {}).forEach(([tubeType, rods]) => {
        if (!Array.isArray(rods)) return;
        cleaned[tubeType] = rods
            .filter(rod => rod && Array.isArray(rod.segments))
            .map(rod => ({
                rodId: rod.rodId || makeRodId(),
                tubeType: rod.tubeType || tubeType,
                done: !!rod.done,
                historyLogged: !!rod.historyLogged,
                inventoryDecrementDone: !!rod.inventoryDecrementDone,
                inventoryDecision: rod.inventoryDecision || null,
                zzxExport: rod.zzxExport && typeof rod.zzxExport === 'object'
                    ? { ...rod.zzxExport } : null,
                segments: rod.segments.map(segment => ({ ...segment }))
            }));
    });
    return cleaned;
}
function makeRodId() {
    return `locked-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
function stablePieceKey(filePath) {
    return String(filePath || '').replace(/\s*\(\s*fatti\s+\d+\s*\)(?=\.zzx$)/i, '').replace(/\\/g, '/').toLowerCase();
}
function buildPieceInstances(pieces) {
    const instances = [];
    (pieces || []).forEach(piece => {
        const logicalKey = piece.logicalKey || stablePieceKey(piece.filePath);
        const quantityToCut = Math.max(0, parseInt(daFareOverrides[piece.filePath] !== undefined ? daFareOverrides[piece.filePath] : piece.quantityNeeded, 10) || 0);
        for (let i = 0; i < quantityToCut; i++) {
            const pieceNumber = (parseInt(piece.completedQuantity, 10) || 0) + i + 1;
            instances.push({
                instanceKey: `${logicalKey}::${pieceNumber}`,
                logicalKey,
                sourceId: piece.id,
                filePath: piece.filePath,
                currentFilePath: piece.filePath,
                fileName: piece.fileName,
                mainFolder: piece.mainFolder,
                tubeType: piece.tubeType,
                length: piece.length,
                segmentHandle: piece?.tubePart?.segment_handle ?? null,
                totalQuantity: piece.totalQuantity,
                completedQuantity: piece.completedQuantity,
                pieceNumber,
                done: false
            });
        }
    });
    return instances;
}
async function buildSummaryPlanFromCurrentView() {
    const planByTube = new Map();
    const nestRequests = [];

    for (const group of (allTubeData || [])) {
        const instances = buildPieceInstances(group.pieces || []);
        const lockedForTube = reconcileLockedRodsForTube(group.tubeType, instances);
        const lockedKeys = new Set();
        const rods = [];

        lockedForTube.forEach(rod => {
            (rod.segments || []).forEach(segment => {
                if (!segment.done && segment.instanceKey) lockedKeys.add(segment.instanceKey);
            });
            if (!rod.done && (rod.segments || []).length > 0) {
                const used = getRodUsedMm(rod.segments);
                // A locked rod with no geometric placements must be
                // recalculated before its free stock can be trusted.
                rods.push({ remaining: used == null ? 0 : Math.max(0, nestingAllowedLengthMm() - used), pieces: [] });
            }
        });

        const freeSegments = instances.filter(segment => !lockedKeys.has(segment.instanceKey));
        planByTube.set(group.tubeType, rods);
        nestRequests.push({ tubeType: group.tubeType, pieces: freeSegments });
    }

    const nestedGroups = await nestGroupsBackend(nestRequests);
    nestedGroups.forEach(group => {
        const rods = planByTube.get(group.tubeType) || [];
        (group.rods || []).forEach(rod => {
            if ((rod.segments || []).length > 0) {
                rods.push({ remaining: rod.remaining, pieces: [] });
            }
        });
    });

    const plan = [];
    for (const [tubeType, rods] of planByTube.entries()) {
        if (rods.length > 0) plan.push({ tubeType, rods });
    }
    return plan;
}
function reconcileLockedRodsForTube(tubeType, currentInstances) {
    const currentByInstance = new Map(currentInstances.map(segment => [segment.instanceKey, segment]));
    const rods = (lockedRods[tubeType] || []).map(rod => {
        const updatedSegments = (rod.segments || []).map(segment => {
            const current = currentByInstance.get(segment.instanceKey);
            if (!current) return { ...segment };
            return {
                ...segment,
                ...current,
                done: !!segment.done,
                currentFilePath: segment.done ? (segment.currentFilePath || segment.filePath || current.filePath) : current.filePath
            };
        });
        const done = updatedSegments.length > 0 && updatedSegments.every(segment => segment.done);
        return { ...rod, tubeType, done, segments: updatedSegments };
    }).filter(rod => (rod.segments || []).length > 0);
    lockedRods[tubeType] = rods;
    return rods;
}
function isUnlockedRodsVisible(tubeType) {
    if (Object.prototype.hasOwnProperty.call(uiPreferences.showUnlockedRodsByTube || {}, tubeType)) {
        return uiPreferences.showUnlockedRodsByTube[tubeType] !== false;
    }
    return uiPreferences.showUnlockedRodsDefault !== false;
}
function toggleUnlockedRodsForTube(tubeType) {
    uiPreferences.showUnlockedRodsByTube = uiPreferences.showUnlockedRodsByTube || {};
    uiPreferences.showUnlockedRodsByTube[tubeType] = !isUnlockedRodsVisible(tubeType);
    saveUiState();
    renderUI();
}
function toggleAllUnlockedRods() {
    uiPreferences.showUnlockedRodsDefault = uiPreferences.showUnlockedRodsDefault === false;
    uiPreferences.showUnlockedRodsByTube = {};
    saveUiState();
    renderUI();
}
async function lockAllUnlockedRods() {
    let rodsAdded = 0;
    const nestRequests = [];
    const nestedByTube = new Map();

    for (const group of (allTubeData || [])) {
        const context = buildGroupNestingContext(group);
        if (context.piecesToNest.length === 0) continue;

        const cached = cachedNestingForGroup(group, context);
        if (cached.rods !== null) {
            nestedByTube.set(group.tubeType, {
                tubeType: group.tubeType,
                rods: cached.rods
            });
        } else {
            nestRequests.push({
                tubeType: group.tubeType,
                pieces: context.piecesToNest
            });
        }
    }

    // Only groups that have never been calculated need backend work.
    if (nestRequests.length > 0) {
        const calculated = await nestGroupsBackend(nestRequests);
        calculated.forEach(group => {
            nestedByTube.set(group.tubeType, group);
        });
    }

    nestedByTube.forEach(group => {
        lockedRods[group.tubeType] = lockedRods[group.tubeType] || [];
        (group.rods || []).forEach(nestedRod => {
            if (!(nestedRod.segments || []).length) return;
            lockedRods[group.tubeType].push({
                rodId: makeRodId(),
                tubeType: group.tubeType,
                done: false,
                historyLogged: false,
                inventoryDecrementDone: false,
                inventoryDecision: null,
                segments: nestedRod.segments.map(segment => ({
                    ...segment,
                    done: false
                }))
            });
            rodsAdded += 1;
        });
    });

    if (rodsAdded === 0) return;

    // Every successfully locked calculated rod is now outside the free pool.
    // Seed an empty cache for groups that have no free pieces left so renderUI
    // does not immediately ask Python to calculate an empty/new nesting set.
    nestedByTube.forEach((_nested, tubeType) => {
        const group = (allTubeData || []).find(
            item => item.tubeType === tubeType
        );
        if (!group) return;
        const context = buildGroupNestingContext(group);
        if (context.piecesToNest.length !== 0) {
            invalidateNestingCache(tubeType);
            return;
        }
        nestingResultCache.set(tubeType, {
            signature: buildClientNestingSignature(
                group,
                context.piecesToNest
            ),
            rods: [],
            backendCacheHit: true
        });
        nestingErrorByTube.delete(tubeType);
    });

    await saveUiState();
    await renderUI();
}
function unlockAllLockedRods() {
    const hasLockedRods = Object.values(lockedRods || {}).some(rods => Array.isArray(rods) && rods.length > 0);
    if (!hasLockedRods) return;
    lockedRods = {};
    invalidateNestingCache();
    saveUiState();
    renderUI();
}
function getLockedRod(tubeType, rodId) {
    return (lockedRods[tubeType] || []).find(rod => rod.rodId === rodId);
}
function clearLockedRodPlacements(rod) {
    if (!rod) return;
    (rod.segments || []).forEach(segment => {
        delete segment.nestPlacement;
    });
}

function lockUnlockedRod(tubeType, segmentKeys) {
    const segments = (segmentKeys || []).map(key => availableSegmentMap.get(key)).filter(Boolean);
    if (segments.length === 0) return;
    const missingPlacement = segments.filter(segment => !segment?.nestPlacement);
    if (missingPlacement.length > 0) {
        console.error('Refusing to lock rod without nesting placements:', missingPlacement);
        alert(
            'Il nesting di questa verga non è ancora disponibile correttamente. ' +
            'Attendi il completamento del calcolo e riprova.'
        );
        return;
    }

    const cachedBeforeLock = nestingResultCache.get(tubeType);
    const rod = {
        rodId: makeRodId(),
        tubeType,
        done: false,
        historyLogged: false,
        inventoryDecrementDone: false,
        inventoryDecision: null,
        segments: segments.map(segment => ({ ...segment, done: false }))
    };
    lockedRods[tubeType] = lockedRods[tubeType] || [];
    lockedRods[tubeType].push(rod);

    // Locking an already-calculated rod does not change any of the remaining
    // placements. Remove that rod from the cached result and re-key the cache
    // to the smaller free-piece set instead of nesting everything again.
    if (!retainCachedNestingAfterRodLock(
        tubeType,
        segmentKeys,
        cachedBeforeLock
    )) {
        invalidateNestingCache(tubeType);
    }

    saveUiState();
    renderUI();
}
function unlockLockedRod(tubeType, rodId) {
    const before = (lockedRods[tubeType] || []).length;
    lockedRods[tubeType] = (lockedRods[tubeType] || []).filter(rod => rod.rodId !== rodId);
    if ((lockedRods[tubeType] || []).length !== before) {
        invalidateNestingCache(tubeType);
    }
    saveUiState();
    renderUI();
}
function removeSegmentFromLockedRod(tubeType, rodId, instanceKey) {
    const rod = getLockedRod(tubeType, rodId);
    if (!rod) return null;
    const index = (rod.segments || []).findIndex(segment => segment.instanceKey === instanceKey);
    if (index < 0) return null;
    const [segment] = rod.segments.splice(index, 1);
    clearLockedRodPlacements(rod);
    delete segment.nestPlacement;
    rod.done = rod.segments.length > 0 && rod.segments.every(item => item.done);
    lockedRods[tubeType] = (lockedRods[tubeType] || []).filter(item => item.segments && item.segments.length > 0);
    return segment;
}
function insertSegmentIntoLockedRod(tubeType, rodId, segment, insertIndex = null) {
    const rod = getLockedRod(tubeType, rodId);
    if (!rod || !segment || segment.done) return false;
    if ((rod.segments || []).some(item => item.instanceKey === segment.instanceKey)) return true;
    // No nominal-length veto: angled cuts can interlock. The drop handler
    // must validate the proposed complete sequence with the geometric solver.
    clearLockedRodPlacements(rod);
    const cleanSegment = { ...segment, done: false };
    delete cleanSegment.nestPlacement;
    if (insertIndex === null || insertIndex < 0 || insertIndex > rod.segments.length) {
        rod.segments.push(cleanSegment);
    } else {
        rod.segments.splice(insertIndex, 0, cleanSegment);
    }
    rod.done = false;
    rod.historyLogged = false;
    rod.inventoryDecrementDone = false;
    return true;
}
function clearSegmentDragState() {
    if (mainContainer) {
        mainContainer.querySelectorAll('.rod-segment.dragging').forEach(segment => segment.classList.remove('dragging'));
    }
    draggedSegment = null;
}
function handleSegmentDragStart(event) {
    const segment = event.target.closest('.rod-segment');
    if (!segment || segment.classList.contains('done')) {
        event.preventDefault();
        return;
    }
    draggedSegment = {
        instanceKey: segment.dataset.segmentKey,
        sourceKind: segment.dataset.rodKind,
        sourceRodId: segment.dataset.rodId,
        tubeType: segment.dataset.tubeType
    };
    if (!draggedSegment.instanceKey || !draggedSegment.sourceKind || !draggedSegment.tubeType) {
        draggedSegment = null;
        event.preventDefault();
        return;
    }
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', draggedSegment.instanceKey || '');
    segment.classList.add('dragging');
}
function handleSegmentDragEnd() {
    clearSegmentDragState();
}
function handleRodDragOver(event) {
    if (!draggedSegment) return;
    const rodBar = event.target.closest('[data-drop-zone="rod"]');
    if (!rodBar) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
}
// Validate new placement before changing any locked-rod contents.
// If a piece cannot fit the rod, the drag is rejected without losing its
// original position or invalidating the free-piece cache.
let lockedRodDropInProgress = false;

async function solveLockedRodDraft(tubeType, rodId, segments) {
    if (!segments.length) return [];
    const pieceSources = {};
    const pieces = segments.map(segment => {
        const source = findPieceById(segment.sourceId);
        pieceSources[segment.sourceId] = {
            sourceId: segment.sourceId,
            tubePart: source?.tubePart || null,
            filePath: source?.filePath || segment.filePath || '',
            fileName: source?.fileName || segment.fileName || ''
        };
        return {
            instanceKey: segment.instanceKey,
            sourceId: segment.sourceId,
            length: segment.length
        };
    });
    const response = await window.pywebview.api.nest_locked_rod_sequence({
        tubeType, rodId, rodLength: 6000,
        segments: pieces, sources: pieceSources,
    });
    if (response?.status !== 'success') {
        throw new Error(response?.message || 'Nesting geometrico della verga non riuscito.');
    }
    const placements = response.rod?.placements || [];
    if (placements.length !== segments.length ||
        placements.some((placement, index) =>
            placement.instance_key !== segments[index].instanceKey)) {
        throw new Error('Il backend ha restituito pezzi o ordine diversi.');
    }
    const used = Number(response.rod?.used);
    if (!Number.isFinite(used) || used > nestingAllowedLengthMm() + 1e-5) {
        throw new Error(`La disposizione ottimizzata supera ${nestingAllowedLengthMm()}mm.`);
    }
    return placements;
}

async function handleRodDrop(event) {
    if (!draggedSegment || lockedRodDropInProgress) return;
    const rodBar = event.target.closest('[data-drop-zone="rod"]');
    if (!rodBar) return;
    event.preventDefault();

    const dragged = { ...draggedSegment };
    clearSegmentDragState();
    const tubeType = rodBar.dataset.tubeType;
    const rodId = rodBar.dataset.rodId;
    const kind = rodBar.dataset.rodKind;
    if (tubeType !== dragged.tubeType) {
        alert('Puoi spostare pezzi solo dentro lo stesso tipo tubo.');
        return;
    }
    if (kind === 'unlocked') {
        if (dragged.sourceKind === 'locked') {
            const moved = removeSegmentFromLockedRod(
                tubeType, dragged.sourceRodId, dragged.instanceKey
            );
            if (moved) {
                invalidateNestingCache(tubeType);
                await saveUiState();
                await renderUI();
            }
        }
        return;
    }
    if (kind !== 'locked') return;

    const targetRod = getLockedRod(tubeType, rodId);
    const sourceRod = dragged.sourceKind === 'locked'
        ? getLockedRod(tubeType, dragged.sourceRodId) : null;
    if (!targetRod || targetRod.done || (sourceRod && sourceRod.done)) return;
    const item = sourceRod
        ? sourceRod.segments.find(s => s.instanceKey === dragged.instanceKey)
        : availableSegmentMap.get(dragged.instanceKey);
    if (!item || item.done) return;

    const targetPiece = event.target.closest('.rod-segment');
    const currentIndex = targetRod.segments.findIndex(
        s => s.instanceKey === targetPiece?.dataset?.segmentKey
    );
    let insertAt = targetRod.segments.length;
    if (currentIndex >= 0) {
        const rect = targetPiece.getBoundingClientRect();
        insertAt = currentIndex + (
            event.clientX > rect.left + rect.width / 2 ? 1 : 0
        );
    }
    const sameRod = sourceRod && sourceRod.rodId === targetRod.rodId;
    let originalIndex = -1;
    let targetDraft = [...targetRod.segments];
    if (sameRod) {
        originalIndex = targetDraft.findIndex(
            s => s.instanceKey === dragged.instanceKey
        );
        if (originalIndex < 0 || targetDraft.length <= 1) return;
        targetDraft.splice(originalIndex, 1);
        if (originalIndex < insertAt) insertAt--;
    }
    if (!sameRod && targetDraft.some(s => s.instanceKey === dragged.instanceKey)) return;
    insertAt = Math.max(0, Math.min(insertAt, targetDraft.length));
    targetDraft.splice(insertAt, 0, item);
    if (sameRod && originalIndex === insertAt) return;

    const sourceDraft = sourceRod && !sameRod
        ? sourceRod.segments.filter(s => s.instanceKey !== dragged.instanceKey)
        : null;
    const targetSnapshot = targetRod.segments.map(s => s.instanceKey).join('|');
    const sourceSnapshot = sourceRod?.segments.map(s => s.instanceKey).join('|');

    lockedRodDropInProgress = true;
    try {
        const targetPlacements = await solveLockedRodDraft(
            tubeType, rodId, targetDraft
        );
        const sourcePlacements = sourceDraft?.length
            ? await solveLockedRodDraft(tubeType, sourceRod.rodId, sourceDraft)
            : [];
        if (
            targetSnapshot !== targetRod.segments.map(s => s.instanceKey).join('|')
            || (sourceRod && sourceSnapshot !==
                sourceRod.segments.map(s => s.instanceKey).join('|'))
        ) {
            throw new Error('La composizione della verga è cambiata. Riprovare.');
        }
        targetRod.segments = targetDraft.map((segment, index) => ({
            ...segment, nestPlacement: targetPlacements[index]
        }));
        targetRod.done = false;
        targetRod.historyLogged = false;
        targetRod.inventoryDecrementDone = false;
        if (sourceDraft) {
            if (sourceDraft.length) {
                sourceRod.segments = sourceDraft.map((segment, index) => ({
                    ...segment, nestPlacement: sourcePlacements[index]
                }));
                sourceRod.done = sourceRod.segments.every(s => s.done);
            } else {
                lockedRods[tubeType] = (lockedRods[tubeType] || [])
                    .filter(r => r.rodId !== sourceRod.rodId);
            }
        }
        if (!sourceRod) invalidateNestingCache(tubeType);
        await saveUiState();
        await renderUI();
    } catch (error) {
        console.error('Geometric rod drag rejected:', error);
        alert(error?.message || 'Il pezzo non entra nella verga dopo il nesting geometrico.');
    } finally {
        lockedRodDropInProgress = false;
    }
}

async function markLockedSegmentFatto(tubeType, rodId, instanceKey) {
    const rod = getLockedRod(tubeType, rodId);
    const segment = rod?.segments?.find(item => item.instanceKey === instanceKey);
    if (!rod || !segment || segment.done) return;
    const response = await window.pywebview.api.mark_locked_segments_fatto([segment]);
    if (!response || response.status !== 'success') {
        alert(response?.message || 'Errore durante aggiornamento pezzo bloccato.');
        return;
    }
    applyLockedCompletionResponse([segment], response);
    await finalizeLockedRodIfDone(rod);
    await saveUiState();
    if (response.popup_message) alert(response.popup_message);
    await loadTubeData();
}
async function markLockedRodFatto(tubeType, rodId) {
    const rod = getLockedRod(tubeType, rodId);
    if (!rod) return;
    const pendingSegments = (rod.segments || []).filter(segment => !segment.done);
    if (pendingSegments.length > 0) {
        const response = await window.pywebview.api.mark_locked_segments_fatto(pendingSegments);
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Errore durante aggiornamento verga bloccata.');
            return;
        }
        applyLockedCompletionResponse(pendingSegments, response);
        if (response.popup_message) alert(response.popup_message);
    }
    await finalizeLockedRodIfDone(rod);
    await saveUiState();
    await loadTubeData();
}
function applyLockedCompletionResponse(segments, response) {
    const updates = response?.segments || {};
    const logicalPathUpdates = new Map();
    segments.forEach(segment => {
        const update = updates[segment.instanceKey] || {};
        segment.done = true;
        if (update.finalPath) segment.currentFilePath = update.finalPath;
        if (update.fileName) segment.fileName = update.fileName;
        if (segment.logicalKey && update.finalPath) {
            logicalPathUpdates.set(segment.logicalKey, update);
        }
    });
    if (logicalPathUpdates.size === 0) return;
    Object.values(lockedRods || {}).forEach(rods => {
        (rods || []).forEach(rod => {
            (rod.segments || []).forEach(segment => {
                const update = logicalPathUpdates.get(segment.logicalKey);
                if (!update) return;
                if (update.finalPath) segment.currentFilePath = update.finalPath;
                if (update.fileName) segment.fileName = update.fileName;
            });
        });
    });
}
async function finalizeLockedRodIfDone(rod) {
    rod.done = (rod.segments || []).length > 0 && rod.segments.every(segment => segment.done);
    if (!rod.done) return;
    if (rod.zzxExport?.path && !rod.zzxExport.archived) {
        try {
            const response = await window.pywebview.api.archive_locked_rod_export({
                rodId: rod.rodId, path: rod.zzxExport.path,
            });
            if (response?.status !== 'success') {
                alert(
                    'Verga completata, ma lo ZZX non è stato spostato in Fatto:\n' +
                    (response?.message || 'Errore sconosciuto.') +
                    '\nUsa il pulsante Archivia ZZX per riprovare.'
                );
                return;
            }
            rod.zzxExport.path = response.path;
            rod.zzxExport.archived = true;
            await saveUiState();
        } catch (error) {
            console.error('Unable to archive completed nested ZZX:', error);
            alert(
                'Verga completata, ma impossibile spostare il ZZX in Fatto. ' +
                'Usa Archivia ZZX per riprovare.'
            );
            return;
        }
    }
    if (!rod.historyLogged) {
        const response = await window.pywebview.api.log_locked_rod_completion(rod);
        if (response && response.status === 'success') {
            rod.historyLogged = true;
        }
    }
    if (!rod.inventoryDecrementDone) {
        await promptInventoryUseForRod(rod);
    }
}
async function promptInventoryUseForRod(rod) {
    pendingInventoryRod = { tubeType: rod.tubeType, rodId: rod.rodId };
    inventoryUseNote.textContent = `Verga completata: ${rod.tubeType}`;
    inventoryUsePosition.innerHTML = '<option value="">Non rimuovere</option>';
    try {
        const response = await window.pywebview.api.get_tube_database_positions_for_tube_type(rod.tubeType);
        if (response && response.status === 'success') {
            (response.positions || []).forEach((position, index) => {
                const option = document.createElement('option');
                option.value = String(index);
                option.textContent = `${position.label} - ${position.quantita}V`;
                option.dataset.payload = JSON.stringify({
                    tube_type: rod.tubeType,
                    source_location: position.source_location,
                    source_ripiano: position.source_ripiano
                });
                inventoryUsePosition.appendChild(option);
            });
        }
    } catch (e) {
        console.error(e);
    }
    inventoryUseModal.style.display = 'flex';
}
function closeInventoryUseModal() {
    if (inventoryUseModal) inventoryUseModal.style.display = 'none';
    pendingInventoryRod = null;
}
async function confirmInventoryUse() {
    if (!pendingInventoryRod) return;
    const rod = getLockedRod(pendingInventoryRod.tubeType, pendingInventoryRod.rodId);
    if (!rod) {
        closeInventoryUseModal();
        return;
    }
    if (rod.zzxExport?.path && !rod.zzxExport.archived) {
        // Never retire the UI rod if the generated cut file has not been
        // archived successfully. Otherwise the file association is lost.
        alert('Archivia prima il file ZZX generato nella cartella Fatto.');
        return;
    }
    const selected = inventoryUsePosition.options[inventoryUsePosition.selectedIndex];
    if (selected && selected.value !== '') {
        const payload = JSON.parse(selected.dataset.payload || '{}');
        const response = await window.pywebview.api.decrement_tube_database_position(payload);
        if (!response || response.status !== 'success') {
            alert(response?.message || 'Errore durante decremento Database Tubi.');
            return;
        }
        rod.inventoryDecision = payload;
    } else {
        rod.inventoryDecision = 'skip';
    }
    rod.inventoryDecrementDone = true;
    lockedRods[rod.tubeType] = (lockedRods[rod.tubeType] || []).filter(item => item.rodId !== rod.rodId);
    await saveUiState();
    closeInventoryUseModal();
    await loadTubeDatabase();
    renderUI();
}

// --- Utilities ---
async function nestGroupsBackend(groupRequests, rodLength = 6000, jobId = null) {
    const sourcePieces = new Map();
    (allTubeData || []).forEach(group => {
        (group.pieces || []).forEach(piece => sourcePieces.set(piece.id, piece));
    });

    const requestByTube = new Map();
    const payload = (groupRequests || []).map(group => {
        const pieces = group.pieces || [];
        requestByTube.set(group.tubeType, pieces);

        const sources = {};
        pieces.forEach(segment => {
            const sourceId = String(segment.sourceId || '');
            if (!sourceId || sources[sourceId]) return;
            const sourcePiece = sourcePieces.get(segment.sourceId);
            sources[sourceId] = {
                sourceId,
                tubePart: sourcePiece?.tubePart || null,
                filePath: sourcePiece?.filePath || '',
                fileName: sourcePiece?.fileName || ''
            };
        });

        return {
            tubeType: group.tubeType,
            sources,
            pieces: pieces.map(segment => ({
                instanceKey: segment.instanceKey,
                sourceId: segment.sourceId,
                length: segment.length
            }))
        };
    });

    if (payload.length === 0) return [];

    const response = await window.pywebview.api.nest_piece_groups(payload, rodLength, jobId);
    if (!response || response.status !== 'success') {
        throw new Error(response?.message || 'Nesting backend non disponibile.');
    }

    return (response.groups || []).map(group => {
        const originals = new Map(
            (requestByTube.get(group.tubeType) || []).map(segment => [segment.instanceKey, segment])
        );

        const rods = (group.rods || []).map(rod => {
            const placements = rod.placements || [];
            const segments = placements.map(placement => {
                const original = originals.get(placement.instance_key);
                if (!original) {
                    throw new Error(`Placement backend sconosciuto: ${placement.instance_key}`);
                }
                return {
                    ...original,
                    nestPlacement: placement
                };
            });

            return {
                ...rod,
                rodLength: rod.rodLength,
                used: rod.used,
                remaining: rod.remaining,
                placements,
                segments
            };
        });

        return {
            tubeType: group.tubeType,
            rods,
            cacheHit: !!group.cacheHit,
            signature: group.signature || null,
            performance: group.performance || null
        };
    });
}

async function debugNestingGroup(tubeType, focusRodNumber = null) {
    const group = (allTubeData || []).find(item => item.tubeType === tubeType);
    if (!group) return;

    const context = buildGroupNestingContext(group);
    const { rods } = cachedNestingForGroup(group, context);
    if (rods === null) {
        alert('Apri il gruppo e attendi la fine del calcolo nesting prima di avviare il debug.');
        return;
    }

    const sourcePieces = new Map(
        (group.pieces || []).map(piece => [piece.id, piece])
    );
    const payload = {
        tubeType,
        pieces: context.piecesToNest.map(segment => {
            const sourcePiece = sourcePieces.get(segment.sourceId);
            return {
                instanceKey: segment.instanceKey,
                sourceId: segment.sourceId,
                length: segment.length,
                tubePart: sourcePiece?.tubePart || null,
                filePath: sourcePiece?.filePath || '',
                fileName: sourcePiece?.fileName || ''
            };
        })
    };

    openSearchModal('Analisi approfondita nesting in corso...');

    try {
        const response = await window.pywebview.api.debug_nesting_group(
            payload,
            rods,
            6000,
            focusRodNumber
        );
        if (!response || response.status !== 'success') {
            openSearchModal(response?.text || response?.message || 'Errore durante il debug nesting.');
            return;
        }
        openSearchModal(response.text || 'Debug completato senza output.');
    } catch (error) {
        console.error('Nesting debug failed:', error);
        openSearchModal('Errore durante il debug nesting. Controlla il terminale.');
    }
}

function getPieceColorHue(piece) {
    const seed = String(piece?.logicalKey || piece?.filePath || piece?.fileName || piece?.length || '');
    let hash = 0;
    for (let i = 0; i < seed.length; i++) {
        hash = ((hash << 5) - hash) + seed.charCodeAt(i);
        hash |= 0;
    }
    return Math.abs(hash) % 360;
}
function getColorForPiece(piece) {
    return `hsl(${getPieceColorHue(piece)}, 70%, 82%)`;
}
function getEdgeColorForPiece(piece) {
    return `hsl(${getPieceColorHue(piece)}, 58%, 42%)`;
}
function findPieceById(pieceId) {
    if (currentPieceMap.has(pieceId)) return currentPieceMap.get(pieceId);
    for (const group of allTubeData) {
        const foundPiece = group.pieces.find(p => p.id === pieceId);
        if (foundPiece) return foundPiece;
    }
    return null;
}
function slugify(value) {
    return String(value || '').replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'tube';
}
function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}
function escapeAttr(value) {
    return escapeHtml(value).replace(/`/g, '&#096;');
}
function formatNumber(value) {
    if (value === null || typeof value === 'undefined') return '';
    return String(value);
}
function parseNonNegativeInteger(value, fallback = 0) {
    const parsed = parseInt(value, 10);
    return Number.isInteger(parsed) && parsed >= 0 ? parsed : fallback;
}
// --- Fast batch stock arrivals / manual In ordine entry ---
let fastTubeMode = 'receive';
let fastTubeSubmitting = false;

function fastTubeElement(id) {
    return document.getElementById(id);
}

function fastTubeSetStatus(message) {
    const status = fastTubeElement('fast-tube-status');
    if (status) status.textContent = message || '';
}

function populateFastTubeLocations() {
    const select = fastTubeElement('fast-tube-location');
    if (!select) return;
    const targets = tubeDatabaseTargets || [];
    select.innerHTML = targets.map(target =>
        '<option value="' + escapeAttr(target.name) + '">' +
        escapeHtml(target.name) + '</option>'
    ).join('');
    const terra = targets.find(target =>
        (target.type || '').toLowerCase() === 'terra' ||
        (target.name || '').trim().toLowerCase() === 'terra'
    );
    if (terra) select.value = terra.name;
    populateFastTubeShelves();
}

function populateFastTubeShelves() {
    const location = fastTubeElement('fast-tube-location')?.value || '';
    const select = fastTubeElement('fast-tube-ripiano');
    if (!select) return;
    const target = (tubeDatabaseTargets || []).find(entry => entry.name === location);
    const names = target?.ripiani || [];
    select.innerHTML = names.map(name =>
        '<option value="' + escapeAttr(name) + '">' +
        escapeHtml(name) + '</option>'
    ).join('');
    const ground = names.find(name => name.trim().toLowerCase() === 'per terra');
    if (ground) select.value = ground;
}

function addFastTubeRow({ focus = true } = {}) {
    const host = fastTubeElement('fast-tube-rows');
    if (!host) return;
    const row = document.createElement('div');
    row.className = 'fast-tube-row';
    row.innerHTML = [
        '<input type="text" class="search-input" data-fast-field="misura" ',
        'placeholder="60x60 oppure Ø60,3" autocomplete="off" aria-label="Misura tubo">',
        '<input type="text" class="search-input" data-fast-field="spessore" ',
        'placeholder="2" inputmode="decimal" autocomplete="off" aria-label="Spessore">',
        '<select class="search-select" data-fast-field="materiale" tabindex="-1" ',
        'title="Materiale (clicca per modificare)" aria-label="Materiale">',
        '<option value="304" selected>304</option><option value="316">316</option>',
        '<option value="430">430</option></select>',
        '<select class="search-select" data-fast-field="finitura" tabindex="-1" ',
        'title="Finitura (clicca per modificare)" aria-label="Finitura">',
        '<option value="2B" selected>2B</option><option value="BA">BA</option></select>',
        '<input type="number" class="search-input" data-fast-field="quantita" ',
        'value="1" min="1" max="100000" step="1" aria-label="Quantità verghe">',
        '<button type="button" class="fast-tube-delete" data-fast-remove ',
        'aria-label="Rimuovi riga" title="Rimuovi riga">×</button>',
    ].join('');
    host.appendChild(row);
    if (focus) row.querySelector('[data-fast-field="misura"]').focus();
    return row;
}

function handleFastTubeRowClick(event) {
    if (!event.target.closest('[data-fast-remove]')) return;
    const host = fastTubeElement('fast-tube-rows');
    event.target.closest('.fast-tube-row')?.remove();
    if (!host?.querySelector('.fast-tube-row')) addFastTubeRow();
}

function handleFastTubeKeydown(event) {
    if (event.target?.dataset?.fastField !== 'quantita' || event.shiftKey) return;
    if (event.key !== 'Tab' && event.key !== 'Enter') return;
    // Direct keyboard path: measure -> thickness -> quantity ->
    // next row measure. Click defaults to override 304 or 2B.
    event.preventDefault();
    const nextRow = event.target.closest('.fast-tube-row')?.nextElementSibling;
    if (nextRow?.classList.contains('fast-tube-row')) {
        nextRow.querySelector('[data-fast-field="misura"]')?.focus();
    } else {
        addFastTubeRow();
    }
}

async function openFastTubeModal(mode = 'receive') {
    const modal = fastTubeElement('fast-tube-modal');
    if (!modal) return;
    fastTubeMode = mode === 'order' ? 'order' : 'receive';
    if (!tubeDatabaseTargets?.length) await loadTubeDatabase();
    fastTubeElement('fast-tube-title').textContent = fastTubeMode === 'receive'
        ? 'Registra arrivo tubi' : 'Aggiungi tubi a In ordine';
    fastTubeElement('fast-tube-confirm').textContent = fastTubeMode === 'receive'
        ? 'Registra arrivo' : 'Segna In ordine';
    fastTubeElement('fast-tube-destination').style.display =
        fastTubeMode === 'receive' ? 'grid' : 'none';
    fastTubeElement('fast-tube-hint').textContent =
        'TAB: Misura → Spessore → Quantità → nuova riga. Materiale 304 e finitura 2B preimpostati; clicca per modificarli.' +
        (fastTubeMode === 'order' ? ' Le quantità indicano le verghe richieste.' : '');
    fastTubeElement('fast-tube-rows').replaceChildren();
    fastTubeSetStatus('');
    populateFastTubeLocations();
    modal.style.display = 'flex';
    addFastTubeRow();
}

function closeFastTubeModal() {
    if (fastTubeSubmitting) return;
    const modal = fastTubeElement('fast-tube-modal');
    if (modal) modal.style.display = 'none';
}

function collectFastTubeRows() {
    const rows = Array.from(
        fastTubeElement('fast-tube-rows')?.querySelectorAll('.fast-tube-row') || []
    );
    const items = [];
    for (let i = 0; i < rows.length; i += 1) {
        const row = rows[i];
        const val = name => row.querySelector('[data-fast-field="' + name + '"]')?.value?.trim() || '';
        const misura = val('misura');
        const spessore = val('spessore');
        // Ignore automatically created trailing blank rows.
        if (!misura && !spessore) continue;
        const quantita = val('quantita');
        if (!misura || !spessore || !/^[0-9]+$/.test(quantita) || Number(quantita) < 1) {
            throw new Error('Riga ' + (i + 1) + ': inserisci misura, spessore e quantità intera positiva.');
        }
        items.push({
            misura,
            spessore,
            materiale: val('materiale') || '304',
            finitura: val('finitura') || '2B',
            quantita,
        });
    }
    if (!items.length) throw new Error('Inserisci almeno una misura e uno spessore.');
    return items;
}

async function submitFastTubeList() {
    if (fastTubeSubmitting) return;
    let items;
    try {
        items = collectFastTubeRows();
    } catch (error) {
        fastTubeSetStatus(error.message);
        return;
    }
    const button = fastTubeElement('fast-tube-confirm');
    const payload = { mode: fastTubeMode, items };
    if (fastTubeMode === 'receive') {
        payload.target_location = fastTubeElement('fast-tube-location')?.value || '';
        payload.target_ripiano = fastTubeElement('fast-tube-ripiano')?.value || '';
        if (!payload.target_location || !payload.target_ripiano) {
            fastTubeSetStatus('Seleziona una ubicazione e un ripiano/zona validi.');
            return;
        }
    }
    fastTubeSubmitting = true;
    if (button) button.disabled = true;
    fastTubeSetStatus('Salvataggio in corso...');
    try {
        const response = await window.pywebview.api.register_fast_tube_list(payload);
        if (!response || response.status !== 'success') {
            fastTubeSetStatus(response?.message || 'Impossibile registrare le righe.');
            return;
        }
        const message = fastTubeMode === 'receive'
            ? 'Arrivo registrato: ' + response.quantity + ' verghe in ' +
              response.location + ' / ' + response.ripiano + '\n' +
              'In ordine rimossi: ' + response.cleared_order_count
            : 'Aggiunti a In ordine: ' + response.rows_count +
              ' tipi di tubo (' + response.quantity + ' verghe richieste).';
        fastTubeElement('fast-tube-modal').style.display = 'none';
        await loadTubeDatabase();
        alert(message + (response.warning ? '\nAttenzione: ' + response.warning : ''));
    } catch (error) {
        console.error(error);
        fastTubeSetStatus('Errore durante arrivo/ordine: ' + String(error));
    } finally {
        fastTubeSubmitting = false;
        if (button) button.disabled = false;
    }
}

// --- DOCX Printout ---


async function generateTTDocxFromSelection(combinedOnly = false) {
    try {
        const resp = await pywebview.api.generate_tt_docx_from_explorer_selection(!!combinedOnly);
        if (!resp) {
            alert('Errore: nessuna risposta dal backend.');
            return;
        }
        if (resp.status === 'success') {
            const lines = [];
            if (resp.generated && resp.generated.length) {
                lines.push('DOCX generati in: ' + (resp.save_dir || ''));
                lines.push('');
                lines.push(...resp.generated);
            }
            if (resp.combined) {
                lines.push('');
                lines.push('Lista TT unica (ottimizzata fra PROD):');
                lines.push(resp.combined);
            }
            if (resp.combined_error) {
                lines.push('');
                lines.push('Lista combinata non generata: ' + resp.combined_error);
            }
            if (resp.failed && resp.failed.length) {
                lines.push('');
                lines.push('Errori:');
                resp.failed.forEach(f => lines.push('- ' + (f.folder || '') + ': ' + (f.error || '')));
            }
            alert(lines.join('\n') || 'Operazione completata.');
        } else {
            alert(resp.message || 'Errore durante la generazione DOCX TT.');
        }
    } catch (e) {
        console.error(e);
        alert('Errore durante la generazione DOCX TT: ' + e);
    }
}
async function generateSummaryDocx() {
    const summaryText = summaryPreview.textContent;
    if (!summaryText || summaryText.includes('in corso') || summaryText.includes('Errore')) {
        alert("Nessun riepilogo valido da generare.");
        return;
    }
    try {
        const response = await window.pywebview.api.save_and_open_summary_docx(summaryText);
        if (response.status === 'success') {
            alert(`File di stampa salvato con successo:\n${response.path}`);
            closeSummaryModal();
        } else {
            alert(`Errore durante la generazione della stampa:\n${response.message || 'Errore sconosciuto'}`);
        }
    } catch (e) {
        console.error('Failed to generate DOCX:', e);
        alert('Un errore critico ha impedito la generazione del file DOCX.');
    }
}

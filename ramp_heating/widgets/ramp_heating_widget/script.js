(function() {
  plugin.log("=== RAMP HEATING PLUGIN LOADED ===");
  
  plugin.registerSlot('header', 'ramp_heating_widget', function(ctx) {
    plugin.log("=== HEADER SLOT RENDERED ===");
  });

  // Widget nel dialog di stampa: toggle temporaneo
  plugin.registerSlot('print-dialog', 'ramp_toggle_ui', function(ctx) {
    var el = ctx.container;
    el.innerHTML = '<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;background:var(--raised);border:1px solid var(--border);cursor:pointer;font-size:12px;margin-top:8px;">' +
      '<input type="checkbox" id="ramp-plugin-toggle" checked> ' +
      '<span>Enable UPS Bed Ramp</span>' +
    '</label>';
  });

  var btnId = 'd-btn-stop-ramp';
  var ctrlBtnsId = 'd-ctrl-btns';
  var isHeating = false;
  var observer = null;

  // Intercetta il pulsante Stop originale
  function interceptStopButton() {
    var stopBtn = document.getElementById('d-btn-cancel');
    if (stopBtn && !stopBtn.dataset.rampIntercepted) {
      stopBtn.dataset.rampIntercepted = 'true';
      var originalOnClick = stopBtn.onclick;
      stopBtn.onclick = function() {
        if (isHeating) {
          plugin.post('cancel', {});
          var ctrlBtns = document.getElementById(ctrlBtnsId);
          if (ctrlBtns) ctrlBtns.style.display = 'none';
          var rampBtn = document.getElementById(btnId);
          if (rampBtn) rampBtn.parentNode.removeChild(rampBtn);
          isHeating = false;
          stopObserver();
        }
        if (originalOnClick) originalOnClick();
      };
    }
  }

  function ensureButton() {
    var ctrlBtns = document.getElementById(ctrlBtnsId);
    if (!ctrlBtns) return;

    if (isHeating) {
      if (ctrlBtns.style.display === 'none' || ctrlBtns.style.display === '') {
        ctrlBtns.style.display = 'flex';
        ctrlBtns.style.gap = '8px';
        ctrlBtns.style.alignItems = 'center';
      }
      interceptStopButton();

      if (!document.getElementById(btnId)) {
        var btn = document.createElement('button');
        btn.id = btnId;
        btn.textContent = 'Stop Ramp';
        btn.style.background = 'var(--err)';
        btn.style.color = '#fff';
        btn.style.border = 'none';
        btn.style.borderRadius = '6px';
        btn.style.padding = '6px 12px';
        btn.style.cursor = 'pointer';
        btn.style.fontWeight = '600';
        btn.style.fontSize = '13px';
        
        btn.onclick = function() {
          plugin.post('cancel', {});
          btn.textContent = 'Stopping...';
          btn.disabled = true;
          btn.style.opacity = '0.7';
        };
        ctrlBtns.appendChild(btn);
      }
    } else {
      var existingBtn = document.getElementById(btnId);
      if (existingBtn) existingBtn.parentNode.removeChild(existingBtn);
    }
  }

  function startObserver() {
    if (observer) return;
    var ctrlBtns = document.getElementById(ctrlBtnsId);
    if (!ctrlBtns) return;

    observer = new MutationObserver(function(mutations) {
      if (isHeating) {
        for (var i = 0; i < mutations.length; i++) {
          if (mutations[i].attributeName === 'style') {
            if (ctrlBtns.style.display === 'none') ctrlBtns.style.display = 'flex';
          }
        }
      }
    });
    observer.observe(ctrlBtns, { attributes: true, attributeFilter: ['style'] });
  }

  function stopObserver() {
    if (observer) { observer.disconnect(); observer = null; }
  }

  // Polling dello stato ogni 1.5 secondi
  plugin.setInterval(function() {
    plugin.fetchJSON('status').then(function(data) {
      var wasHeating = isHeating;
      isHeating = !!data.heating;
      if (isHeating && !wasHeating) startObserver();
      else if (!isHeating && wasHeating) stopObserver();
      ensureButton();
    }).catch(function() {});
  }, 1500);

  // Intercetta l'avvio della stampa
  plugin.on('print:before-start', function(ctx) {
    plugin.log("=== PRINT BEFORE START INTERCEPTED ===");
    plugin.log("Filename: " + ctx.storeFilename);
    
    // Leggi lo stato del toggle dal DOM
    var toggle = document.getElementById('ramp-plugin-toggle');
    var rampEnabled = toggle ? (toggle.checked ? 1 : 0) : 1;
    
    // Passa lo stato al backend tramite ctx.extra
    ctx.extra.rampEnabled = rampEnabled;
    
    // Se disabilitato, non fare nulla e lascia partire la stampa normale
    if (!rampEnabled) return;

    // Annulla l'avvio nativo
    ctx.cancel('Starting UPS-safe bed pre-heating ramp...');
    
    // Chiudi il dialog simulando il click su "Cancel"
    var cancelBtn = document.getElementById('fd-cancel');
    if (cancelBtn) cancelBtn.click();
    
    // Avvia la rampa
    plugin.post('preheat_and_print', { 
      storeFilename: ctx.storeFilename,
      rampEnabled: rampEnabled
    });
  });
})();
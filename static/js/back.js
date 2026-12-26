// Pulsante «Indietro» delle pagine di errore (senza codice nella pagina: la CSP non lo permette).
document.querySelectorAll('[data-back]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); history.back(); }));

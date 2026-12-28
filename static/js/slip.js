(function () {
    'use strict';
    const printBtn = document.getElementById('print-slip-btn');
    if (printBtn) {
        printBtn.addEventListener('click', function () {
            window.print();
        });
    }
})();

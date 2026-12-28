/* ==========================================================================
   Bistouria.ma — Storefront Logic, UTM Attribution, Pixels & ECOS Checklist
   ========================================================================== */

(function () {
    'use strict';

    const MOROCCAN_PHONE_RE = /^(?:(?:\+|00)?212|0)[5-7]\d{8}$/;
    const FORMULA_PREFIX_RE = /^[=+\-@]/;
    const UTM_STORAGE_KEY = 'bistouria_utm_v1';
    const CHECKLIST_STORAGE_KEY = 'bistouria_ecos_checklist_v1';
    const UTM_KEYS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content'];
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    /* ---------- 1. Automatic UTM Campaign Capture & Persistence ---------- */
    function captureIncomingUtms() {
        try {
            const params = new URLSearchParams(window.location.search);
            const incoming = {};
            let hasAny = false;
            UTM_KEYS.forEach((key) => {
                const val = (params.get(key) || '').trim();
                if (val) {
                    incoming[key] = val.slice(0, 120);
                    hasAny = true;
                }
            });
            if (hasAny) {
                const existingRaw = window.sessionStorage.getItem(UTM_STORAGE_KEY);
                const existing = existingRaw ? JSON.parse(existingRaw) : {};
                const merged = Object.assign({}, existing, incoming);
                window.sessionStorage.setItem(UTM_STORAGE_KEY, JSON.stringify(merged));
            }
        } catch (_err) {
            // Ignore storage errors in restricted private-mode WebViews
        }
    }

    function getStoredUtms() {
        const result = {
            utm_source: '',
            utm_medium: '',
            utm_campaign: '',
            utm_content: ''
        };
        try {
            const raw = window.sessionStorage.getItem(UTM_STORAGE_KEY);
            if (raw) {
                const parsed = JSON.parse(raw);
                UTM_KEYS.forEach((key) => {
                    if (typeof parsed[key] === 'string') {
                        result[key] = parsed[key].trim().slice(0, 120);
                    }
                });
            }
        } catch (_err) {
            // Fallback to current URL query parameters if sessionStorage unavailable
        }
        try {
            const params = new URLSearchParams(window.location.search);
            UTM_KEYS.forEach((key) => {
                if (!result[key] && params.get(key)) {
                    result[key] = params.get(key).trim().slice(0, 120);
                }
            });
        } catch (_err) {
            // No-op
        }
        return result;
    }

    captureIncomingUtms();

    /* ---------- 2. Optional Meta & TikTok Pixel Event Helpers ---------- */
    let checkoutInitiated = false;

    function fireInitiateCheckout(productKey, estimatedValueMad) {
        if (checkoutInitiated) return;
        checkoutInitiated = true;
        const val = Number(estimatedValueMad) || 0;
        if (typeof window.fbq === 'function') {
            window.fbq('track', 'InitiateCheckout', {
                value: val,
                currency: 'MAD',
                content_ids: [productKey],
                content_type: 'product'
            });
        }
        if (window.ttq && typeof window.ttq.track === 'function') {
            window.ttq.track('InitiateCheckout', {
                value: val,
                currency: 'MAD',
                content_id: productKey,
                content_type: 'product'
            });
        }
    }

    function fireOrderConversion(productKey, amountMad, orderRef) {
        const val = Number(amountMad) || 0;
        if (typeof window.fbq === 'function') {
            window.fbq('track', 'Purchase', {
                value: val,
                currency: 'MAD',
                content_ids: [productKey],
                content_type: 'product',
                order_id: orderRef
            });
        }
        if (window.ttq && typeof window.ttq.track === 'function') {
            window.ttq.track('SubmitForm', {
                value: val,
                currency: 'MAD',
                content_id: productKey,
                content_type: 'product'
            });
            window.ttq.track('CompletePayment', {
                value: val,
                currency: 'MAD',
                content_id: productKey,
                content_type: 'product'
            });
        }
    }

    /* ---------- 3. Accessible Smooth FAQ Accordion ---------- */
    const faqTriggers = Array.from(document.querySelectorAll('.faq-trigger'));
    if (faqTriggers.length > 0) {
        function toggleFaq(targetBtn, forceOpen) {
            const parentItem = targetBtn.closest('.faq-item');
            const isCurrentlyOpen = targetBtn.getAttribute('aria-expanded') === 'true';
            const willOpen = typeof forceOpen === 'boolean' ? forceOpen : !isCurrentlyOpen;

            if (willOpen) {
                faqTriggers.forEach((btn) => {
                    if (btn !== targetBtn) {
                        btn.setAttribute('aria-expanded', 'false');
                        const item = btn.closest('.faq-item');
                        if (item) item.classList.remove('is-open');
                    }
                });
            }

            targetBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            if (parentItem) {
                parentItem.classList.toggle('is-open', willOpen);
            }
        }

        faqTriggers.forEach((btn, idx) => {
            btn.addEventListener('click', () => toggleFaq(btn));
            btn.addEventListener('keydown', (e) => {
                let nextIdx = null;
                if (e.key === 'ArrowDown') nextIdx = (idx + 1) % faqTriggers.length;
                else if (e.key === 'ArrowUp') nextIdx = (idx - 1 + faqTriggers.length) % faqTriggers.length;
                else if (e.key === 'Home') nextIdx = 0;
                else if (e.key === 'End') nextIdx = faqTriggers.length - 1;

                if (nextIdx !== null) {
                    e.preventDefault();
                    faqTriggers[nextIdx].focus();
                }
            });
        });
    }

    /* ---------- 4. Interactive Browser-Only ECOS Checklist (/guide) ---------- */
    const checklistContainer = document.getElementById('ecos-checklist');
    if (checklistContainer) {
        const checkboxes = Array.from(checklistContainer.querySelectorAll('.ecos-check-input'));
        const progressCountEl = document.getElementById('ecos-progress-count');
        const progressBarEl = document.getElementById('ecos-progress-bar');
        const resetBtn = document.getElementById('ecos-reset-btn');

        function loadChecklistState() {
            try {
                const saved = JSON.parse(window.localStorage.getItem(CHECKLIST_STORAGE_KEY) || '[]');
                if (Array.isArray(saved)) {
                    checkboxes.forEach((cb) => {
                        cb.checked = saved.includes(cb.value);
                    });
                }
            } catch (_err) {
                // Ignore storage restrictions
            }
        }

        function saveAndRenderChecklist() {
            const checkedValues = checkboxes.filter((cb) => cb.checked).map((cb) => cb.value);
            const total = checkboxes.length;
            const done = checkedValues.length;
            const pct = total > 0 ? Math.round((done / total) * 100) : 0;

            if (progressCountEl) {
                progressCountEl.textContent = `${done} / ${total}`;
            }
            if (progressBarEl) {
                progressBarEl.style.width = `${pct}%`;
            }
            checkboxes.forEach((cb) => {
                const row = cb.closest('.ecos-check-item');
                if (row) row.classList.toggle('is-checked', cb.checked);
            });

            try {
                window.localStorage.setItem(CHECKLIST_STORAGE_KEY, JSON.stringify(checkedValues));
            } catch (_err) {
                // Ignore storage restrictions
            }
        }

        loadChecklistState();
        saveAndRenderChecklist();

        checkboxes.forEach((cb) => {
            cb.addEventListener('change', saveAndRenderChecklist);
        });

        if (resetBtn) {
            resetBtn.addEventListener('click', () => {
                checkboxes.forEach((cb) => {
                    cb.checked = false;
                });
                saveAndRenderChecklist();
            });
        }
    }

    /* ---------- 5. Smart Order Form, Inline Validation & Modal ---------- */
    const orderForm = document.getElementById('order-form');
    const mobileStickyCta = document.querySelector('.mobile-sticky-cta');

    if (orderForm) {
        const {
            whatsapp,
            waGreeting,
            waName,
            waPhone,
            waCity,
            waProduct,
            waAddons,
            waDelivery,
            summaryDeliveryPending,
            summaryDeliveryCod,
            submitDefault,
            submitLoading,
            errNetwork,
            errRateLimit,
            modalRefLabel,
            copyDefault,
            copySuccess
        } = orderForm.dataset;

        const productSelect = document.getElementById('product');
        const nameInput = document.getElementById('name');
        const phoneInput = document.getElementById('phone');
        const citySelect = document.getElementById('city');

        const groupName = document.getElementById('group-name');
        const groupPhone = document.getElementById('group-phone');
        const groupCity = document.getElementById('group-city');
        const errorName = document.getElementById('error-name');
        const errorPhone = document.getElementById('error-phone');
        const errorCity = document.getElementById('error-city');

        const formAlert = document.getElementById('order-form-alert');
        const formAlertText = document.getElementById('order-form-alert-text');
        const submitBtn = document.getElementById('order-submit-btn');
        const submitLabel = document.getElementById('order-submit-label');
        const submitSpinner = submitBtn ? submitBtn.querySelector('.btn-spinner') : null;
        const submitWaIcon = submitBtn ? submitBtn.querySelector('.btn-wa-icon') : null;

        const addonPadRow = document.getElementById('addon-pad-row');
        const addonPadCheckbox = document.getElementById('addon-pad');
        const addonCheckboxes = document.querySelectorAll('.addon-checkbox');
        const tangierBox = document.getElementById('tangier-delivery-box');
        const otherCityNote = document.getElementById('other-city-note');
        const upgradeNudge = document.getElementById('pad-upgrade-nudge');
        const upgradePack2Btn = document.getElementById('upgrade-pack2-btn');
        const tangierRadios = document.querySelectorAll('input[name="tangier_mode"]');
        const selectProductButtons = document.querySelectorAll('[data-select-product]');

        const summaryProductEl = document.getElementById('summary-product');
        const summaryAddonsRow = document.getElementById('summary-addons-row');
        const summaryAddonsEl = document.getElementById('summary-addons');
        const summaryDeliveryEl = document.getElementById('summary-delivery');

        // Modal elements
        const orderModal = document.getElementById('order-modal');
        const modalOrderRef = document.getElementById('modal-order-ref');
        const modalSummaryProduct = document.getElementById('modal-summary-product');
        const modalSummaryAddonsRow = document.getElementById('modal-summary-addons-row');
        const modalSummaryAddons = document.getElementById('modal-summary-addons');
        const modalSummaryCity = document.getElementById('modal-summary-city');
        const modalSummaryDelivery = document.getElementById('modal-summary-delivery');
        const modalWaLink = document.getElementById('modal-wa-link');
        const modalCopyBtn = document.getElementById('modal-copy-btn');
        const modalCopyLabel = document.getElementById('modal-copy-label');
        const modalTrackLink = document.getElementById('modal-track-link');
        const modalCloseTriggers = document.querySelectorAll('[data-modal-close]');

        let currentWhatsAppMessage = '';
        let copyFeedbackTimer = null;
        const touched = { name: false, phone: false, city: false };

        function getEstimatedTotalMad() {
            const selectedOpt = productSelect.selectedOptions[0];
            let total = Number((selectedOpt && selectedOpt.dataset.price) || 0);
            addonCheckboxes.forEach((cb) => {
                const optionRow = cb.closest('.addon-option');
                if (cb.checked && optionRow && !optionRow.classList.contains('is-hidden')) {
                    total += Number(cb.dataset.price || 0);
                }
            });
            return total;
        }

        function setFieldState(groupEl, inputEl, errorEl, isValid, showError) {
            if (!groupEl || !inputEl || !errorEl) return;
            if (isValid) {
                groupEl.classList.remove('is-invalid');
                groupEl.classList.add('is-valid');
                inputEl.setAttribute('aria-invalid', 'false');
                errorEl.classList.add('is-hidden');
            } else if (showError) {
                groupEl.classList.remove('is-valid');
                groupEl.classList.add('is-invalid');
                inputEl.setAttribute('aria-invalid', 'true');
                errorEl.classList.remove('is-hidden');
            } else {
                groupEl.classList.remove('is-valid', 'is-invalid');
                inputEl.removeAttribute('aria-invalid');
                errorEl.classList.add('is-hidden');
            }
        }

        function validateName(showError) {
            const val = nameInput.value.trim();
            const valid = val.length >= 2 && val.length <= 120 && !FORMULA_PREFIX_RE.test(val);
            setFieldState(groupName, nameInput, errorName, valid, showError);
            return valid;
        }

        function validatePhone(showError) {
            const cleaned = phoneInput.value.trim().replace(/[\s.\-()]+/g, '');
            const valid = MOROCCAN_PHONE_RE.test(cleaned);
            setFieldState(groupPhone, phoneInput, errorPhone, valid, showError);
            return valid;
        }

        function validateCity(showError) {
            const valid = Boolean(citySelect.value);
            setFieldState(groupCity, citySelect, errorCity, valid, showError);
            return valid;
        }

        function showFormAlert(msg) {
            if (!formAlert || !formAlertText) return;
            formAlertText.textContent = msg || errNetwork;
            formAlert.classList.remove('is-hidden');
        }

        function hideFormAlert() {
            if (formAlert) formAlert.classList.add('is-hidden');
        }

        function setSubmitting(isLoading) {
            if (!submitBtn) return;
            submitBtn.disabled = isLoading;
            submitBtn.classList.toggle('is-loading', isLoading);
            submitBtn.setAttribute('aria-busy', isLoading ? 'true' : 'false');
            if (submitSpinner) submitSpinner.classList.toggle('is-hidden', !isLoading);
            if (submitWaIcon) submitWaIcon.classList.toggle('is-hidden', isLoading);
            if (submitLabel) {
                submitLabel.textContent = isLoading ? submitLoading : submitDefault;
            }
        }

        function getSelectedAddons() {
            const selected = [];
            addonCheckboxes.forEach((cb) => {
                const optionRow = cb.closest('.addon-option');
                if (cb.checked && optionRow && !optionRow.classList.contains('is-hidden')) {
                    selected.push(cb.dataset.label);
                }
            });
            return selected;
        }

        function getDeliveryLabel() {
            const cityVal = citySelect.value;
            if (!cityVal) return summaryDeliveryPending;
            if (cityVal === 'Tanger') {
                const checkedRadio = document.querySelector('input[name="tangier_mode"]:checked');
                return checkedRadio ? checkedRadio.dataset.label : summaryDeliveryCod;
            }
            return summaryDeliveryCod;
        }

        function updateOrderUX() {
            const productVal = productSelect.value;
            const cityVal = citySelect.value;

            const allowExtraPad = (productVal === 'kit' || productVal === 'pad1' || productVal === 'pad2');
            addonPadRow.classList.toggle('is-hidden', !allowExtraPad);
            if (!allowExtraPad) {
                addonPadCheckbox.checked = false;
            }

            const isTangier = (cityVal === 'Tanger');
            const isOtherCity = (cityVal !== '' && !isTangier);
            tangierBox.classList.toggle('is-hidden', !isTangier);
            otherCityNote.classList.toggle('is-hidden', !isOtherCity);

            const showPadNudge = isOtherCity && (productVal === 'pad1' || productVal === 'pad2');
            upgradeNudge.classList.toggle('is-hidden', !showPadNudge);

            summaryProductEl.textContent = productSelect.selectedOptions[0].text;
            const addons = getSelectedAddons();
            if (addons.length > 0) {
                summaryAddonsEl.textContent = addons.join(' + ');
                summaryAddonsRow.classList.remove('is-hidden');
            } else {
                summaryAddonsRow.classList.add('is-hidden');
            }
            summaryDeliveryEl.textContent = getDeliveryLabel();
        }

        function selectProduct(productKey) {
            productSelect.value = productKey;
            updateOrderUX();
            fireInitiateCheckout(productSelect.value, getEstimatedTotalMad());
            orderForm.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth' });
        }

        function upgradeToPack2() {
            productSelect.value = 'pack2';
            updateOrderUX();
        }

        function openConfirmationModal(details) {
            if (!orderModal) return;
            modalOrderRef.textContent = details.refCode;
            modalSummaryProduct.textContent = details.productText;
            if (details.addons.length > 0) {
                modalSummaryAddons.textContent = details.addons.join(' + ');
                modalSummaryAddonsRow.classList.remove('is-hidden');
            } else {
                modalSummaryAddonsRow.classList.add('is-hidden');
            }
            modalSummaryCity.textContent = details.cityText;
            modalSummaryDelivery.textContent = details.deliveryLabel;
            modalWaLink.href = `https://wa.me/${whatsapp}?text=${encodeURIComponent(details.message)}`;
            currentWhatsAppMessage = details.message;

            if (modalTrackLink) {
                const langParam = document.documentElement.lang === 'en' ? 'lang=en&' : '';
                modalTrackLink.href = `/suivi?${langParam}ref=${encodeURIComponent(details.refCode)}`;
            }

            if (modalCopyBtn && modalCopyLabel) {
                modalCopyBtn.classList.remove('is-copied');
                modalCopyLabel.textContent = copyDefault;
            }

            orderModal.classList.remove('is-hidden');
            document.body.classList.add('modal-open');
            if (mobileStickyCta) mobileStickyCta.classList.add('is-hidden');
            modalWaLink.focus();
        }

        function closeConfirmationModal() {
            if (!orderModal || orderModal.classList.contains('is-hidden')) return;
            orderModal.classList.add('is-hidden');
            document.body.classList.remove('modal-open');
            if (submitBtn) submitBtn.focus();
        }

        async function copyTextWithFallback(text) {
            if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
                try {
                    await navigator.clipboard.writeText(text);
                    return true;
                } catch (_err) {
                    // Fallback below for restricted in-app browsers (Instagram WebView)
                }
            }
            const tempArea = document.createElement('textarea');
            tempArea.value = text;
            tempArea.setAttribute('readonly', '');
            tempArea.style.position = 'fixed';
            tempArea.style.opacity = '0';
            tempArea.style.left = '-9999px';
            document.body.appendChild(tempArea);
            tempArea.select();
            tempArea.setSelectionRange(0, text.length);
            let copied = false;
            try {
                copied = document.execCommand('copy');
            } catch (_err) {
                copied = false;
            }
            document.body.removeChild(tempArea);
            return copied;
        }

        async function handleOrderSubmit(e) {
            e.preventDefault();
            hideFormAlert();

            touched.name = true;
            touched.phone = true;
            touched.city = true;

            const isNameOk = validateName(true);
            const isPhoneOk = validatePhone(true);
            const isCityOk = validateCity(true);

            if (!isNameOk || !isPhoneOk || !isCityOk) {
                const firstInvalid = !isNameOk ? nameInput : (!isPhoneOk ? phoneInput : citySelect);
                firstInvalid.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'center' });
                firstInvalid.focus({ preventScroll: true });
                return;
            }

            const productKey = productSelect.value;
            const productText = productSelect.selectedOptions[0].text;
            const name = nameInput.value.trim();
            const phone = phoneInput.value.trim();
            const cityText = citySelect.selectedOptions[0].text;
            const addons = getSelectedAddons();
            const deliveryLabel = getDeliveryLabel();
            const checkedTangierMode = document.querySelector('input[name="tangier_mode"]:checked');
            const honeypotInput = document.getElementById('website');
            const utms = getStoredUtms();

            const orderDetails = Object.assign({
                lang: document.documentElement.lang,
                name,
                phone,
                city: cityText,
                product_key: productKey,
                product_label: productText,
                addons,
                delivery_mode: citySelect.value === 'Tanger'
                    ? (checkedTangierMode ? checkedTangierMode.value : '')
                    : (citySelect.value ? 'cod' : ''),
                website: honeypotInput ? honeypotInput.value : ''
            }, utms);

            setSubmitting(true);
            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), 8000);

            try {
                const response = await fetch('/api/orders', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(orderDetails),
                    signal: controller.signal
                });

                if (response.status === 429) {
                    showFormAlert(errRateLimit);
                    return;
                }

                const payload = await response.json().catch(() => null);
                if (!response.ok || !payload || payload.status !== 'ok') {
                    showFormAlert((payload && payload.message) ? payload.message : errNetwork);
                    return;
                }

                const refCode = payload.order_ref
                    ? payload.order_ref
                    : (payload.order_id ? `BST-${String(payload.order_id).padStart(4, '0')}` : 'BST-OK');
                const dynamicMad = typeof payload.amount_mad === 'number'
                    ? payload.amount_mad
                    : getEstimatedTotalMad();

                fireOrderConversion(productKey, dynamicMad, refCode);

                const lines = [
                    waGreeting,
                    `- ${modalRefLabel} : ${refCode}`,
                    `- ${waName} : ${name}`,
                    `- ${waPhone} : ${phone}`,
                    `- ${waCity} : ${cityText}`,
                    `- ${waProduct} : ${productText}`
                ];
                if (addons.length > 0) {
                    lines.push(`- ${waAddons} : ${addons.join(' + ')}`);
                }
                lines.push(`- ${waDelivery} : ${deliveryLabel}`);

                openConfirmationModal({
                    refCode,
                    productText,
                    addons,
                    cityText,
                    deliveryLabel,
                    message: lines.join('\n')
                });
            } catch (_err) {
                showFormAlert(errNetwork);
            } finally {
                clearTimeout(timeoutId);
                setSubmitting(false);
            }
        }

        // Trigger InitiateCheckout once when student begins interacting with #order-form
        orderForm.addEventListener('focusin', () => {
            fireInitiateCheckout(productSelect.value, getEstimatedTotalMad());
        }, { once: true });

        // Field validation events
        nameInput.addEventListener('blur', () => {
            touched.name = true;
            validateName(true);
        });
        nameInput.addEventListener('input', () => {
            if (touched.name) validateName(true);
        });

        phoneInput.addEventListener('blur', () => {
            touched.phone = true;
            validatePhone(true);
        });
        phoneInput.addEventListener('input', () => {
            if (touched.phone) validatePhone(true);
        });

        citySelect.addEventListener('change', () => {
            touched.city = true;
            validateCity(true);
            updateOrderUX();
        });

        selectProductButtons.forEach((btn) => {
            btn.addEventListener('click', () => {
                selectProduct(btn.dataset.selectProduct);
            });
        });

        if (upgradePack2Btn) {
            upgradePack2Btn.addEventListener('click', upgradeToPack2);
        }

        if (modalCopyBtn) {
            modalCopyBtn.addEventListener('click', async () => {
                if (!currentWhatsAppMessage) return;
                const ok = await copyTextWithFallback(currentWhatsAppMessage);
                if (ok && modalCopyLabel) {
                    modalCopyBtn.classList.add('is-copied');
                    modalCopyLabel.textContent = copySuccess;
                    clearTimeout(copyFeedbackTimer);
                    copyFeedbackTimer = setTimeout(() => {
                        modalCopyBtn.classList.remove('is-copied');
                        modalCopyLabel.textContent = copyDefault;
                    }, 2600);
                }
            });
        }

        modalCloseTriggers.forEach((el) => {
            el.addEventListener('click', closeConfirmationModal);
        });

        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') closeConfirmationModal();
        });

        orderForm.addEventListener('submit', handleOrderSubmit);
        productSelect.addEventListener('change', updateOrderUX);
        addonCheckboxes.forEach((cb) => cb.addEventListener('change', updateOrderUX));
        tangierRadios.forEach((radio) => radio.addEventListener('change', updateOrderUX));
        updateOrderUX();

        if ('IntersectionObserver' in window && mobileStickyCta) {
            const orderSection = document.getElementById('order') || orderForm;
            const orderFormObserver = new IntersectionObserver((entries) => {
                entries.forEach((entry) => {
                    const isModalOpen = orderModal && !orderModal.classList.contains('is-hidden');
                    const shouldHideCta = entry.isIntersecting || isModalOpen;
                    mobileStickyCta.classList.toggle('is-hidden', shouldHideCta);
                    document.body.classList.toggle('order-in-view', entry.isIntersecting);
                });
            }, { threshold: 0.08 });
            orderFormObserver.observe(orderSection);
        }
    }

    /* ---------- 6. Header Scroll State, Back-to-Top & Scroll Reveal ---------- */
    const header = document.querySelector('header');
    const backToTopBtn = document.getElementById('back-to-top');

    function handleWindowScroll() {
        const y = window.scrollY;
        if (header) {
            header.classList.toggle('is-scrolled', y > 8);
        }
        if (backToTopBtn) {
            backToTopBtn.classList.toggle('is-visible', y > 480);
        }
    }

    handleWindowScroll();
    window.addEventListener('scroll', handleWindowScroll, { passive: true });

    if (backToTopBtn) {
        backToTopBtn.addEventListener('click', () => {
            window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
        });
    }

    if (!reduceMotion && 'IntersectionObserver' in window) {
        const targets = document.querySelectorAll(
            '.section-head, .trust-grid, .feature-card, .edu-notice, .product-card, .group-banner, ' +
            '.comparison-card, .technique-card, .techniques-cta, .faq-item, .order-box'
        );
        const observer = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    entry.target.classList.add('is-visible');
                    observer.unobserve(entry.target);
                }
            });
        }, { threshold: 0.1, rootMargin: '0px 0px -30px 0px' });

        targets.forEach((el) => {
            const position = Array.prototype.indexOf.call(el.parentNode.children, el);
            el.style.setProperty('--reveal-delay', (position % 4) * 80 + 'ms');
            el.classList.add('reveal-item');
            observer.observe(el);
        });
    }
})();

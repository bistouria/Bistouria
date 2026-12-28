/* ==========================================================================
   Bistouria.ma — Storefront Logic & Progressive Enhancements
   ========================================================================== */

(function () {
    'use strict';

    const orderForm = document.getElementById('order-form');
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
            summaryDeliveryCod
        } = orderForm.dataset;

        const productSelect = document.getElementById('product');
        const citySelect = document.getElementById('city');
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

            // 1. Show/hide extra silicone pad add-on to avoid duplication on multi-pad/group packs
            const allowExtraPad = (productVal === 'kit' || productVal === 'pad1' || productVal === 'pad2');
            addonPadRow.classList.toggle('is-hidden', !allowExtraPad);
            if (!allowExtraPad) {
                addonPadCheckbox.checked = false;
            }

            // 2. Smart delivery options by city
            const isTangier = (cityVal === 'Tanger');
            const isOtherCity = (cityVal !== '' && !isTangier);
            tangierBox.classList.toggle('is-hidden', !isTangier);
            otherCityNote.classList.toggle('is-hidden', !isOtherCity);

            // 3. Upgrade nudge for single pad orders outside Tangier
            const showPadNudge = isOtherCity && (productVal === 'pad1' || productVal === 'pad2');
            upgradeNudge.classList.toggle('is-hidden', !showPadNudge);

            // 4. Live order summary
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
            orderForm.scrollIntoView({ behavior: 'smooth' });
        }

        function upgradeToPack2() {
            productSelect.value = 'pack2';
            updateOrderUX();
        }

        async function sendWhatsAppOrder(e) {
            e.preventDefault();
            const productText = productSelect.selectedOptions[0].text;
            const name = document.getElementById('name').value.trim();
            const phone = document.getElementById('phone').value.trim();
            const cityText = citySelect.selectedOptions[0].text;
            const addons = getSelectedAddons();
            const deliveryLabel = getDeliveryLabel();
            const checkedTangierMode = document.querySelector('input[name="tangier_mode"]:checked');
            const honeypotInput = document.getElementById('website');
            const orderDetails = {
                lang: document.documentElement.lang,
                name,
                phone,
                city: cityText,
                product_key: productSelect.value,
                product_label: productText,
                addons,
                delivery_mode: citySelect.value === 'Tanger'
                    ? (checkedTangierMode ? checkedTangierMode.value : '')
                    : (citySelect.value ? 'cod' : ''),
                website: honeypotInput ? honeypotInput.value : ''
            };

            const lines = [
                waGreeting,
                `- ${waName} : ${name}`,
                `- ${waPhone} : ${phone}`,
                `- ${waCity} : ${cityText}`,
                `- ${waProduct} : ${productText}`
            ];

            if (addons.length > 0) {
                lines.push(`- ${waAddons} : ${addons.join(' + ')}`);
            }
            lines.push(`- ${waDelivery} : ${deliveryLabel}`);

            const message = lines.join('\n');
            let timeoutId;
            const timeout = new Promise((resolve) => {
                timeoutId = setTimeout(resolve, 800);
            });
            await Promise.race([
                fetch('/api/orders', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(orderDetails),
                    keepalive: true
                }).catch(() => null),
                timeout
            ]);
            clearTimeout(timeoutId);
            window.location.href = `https://wa.me/${whatsapp}?text=${encodeURIComponent(message)}`;
        }

        selectProductButtons.forEach((btn) => {
            btn.addEventListener('click', () => {
                selectProduct(btn.dataset.selectProduct);
            });
        });

        if (upgradePack2Btn) {
            upgradePack2Btn.addEventListener('click', upgradeToPack2);
        }

        orderForm.addEventListener('submit', sendWhatsAppOrder);
        productSelect.addEventListener('change', updateOrderUX);
        citySelect.addEventListener('change', updateOrderUX);
        addonCheckboxes.forEach((cb) => cb.addEventListener('change', updateOrderUX));
        tangierRadios.forEach((radio) => radio.addEventListener('change', updateOrderUX));
        updateOrderUX();

        const mobileStickyCta = document.querySelector('.mobile-sticky-cta');
        if ('IntersectionObserver' in window && mobileStickyCta) {
            const orderFormObserver = new IntersectionObserver((entries) => {
                entries.forEach((entry) => {
                    mobileStickyCta.classList.toggle('is-hidden', entry.isIntersecting);
                });
            });
            orderFormObserver.observe(orderForm);
        }
    }

    /* Visual enhancements: header scroll state + scroll reveal */
    const header = document.querySelector('header');
    if (header) {
        const onScroll = function () {
            header.classList.toggle('is-scrolled', window.scrollY > 8);
        };
        onScroll();
        window.addEventListener('scroll', onScroll, { passive: true });
    }

    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduceMotion || !('IntersectionObserver' in window)) return;

    const targets = document.querySelectorAll(
        '.section-head, .trust-grid, .feature-card, .edu-notice, .product-card, .group-banner, ' +
        '.comparison-card, .technique-card, .techniques-cta, .faq-item, .order-box'
    );
    const observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
            if (entry.isIntersecting) {
                entry.target.classList.add('is-visible');
                observer.unobserve(entry.target);
            }
        });
    }, { threshold: 0.1, rootMargin: '0px 0px -30px 0px' });

    targets.forEach(function (el) {
        const position = Array.prototype.indexOf.call(el.parentNode.children, el);
        el.style.setProperty('--reveal-delay', (position % 4) * 80 + 'ms');
        el.classList.add('reveal-item');
        observer.observe(el);
    });
})();

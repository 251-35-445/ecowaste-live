
// ==========================================
// ECOWASTE - MAIN JAVASCRIPT
// ==========================================

document.addEventListener("DOMContentLoaded", function () {

    console.log("EcoWaste Website Loaded Successfully!");

    // --------------------------------------
    // 1. NAVBAR ACTIVE LINK
    // --------------------------------------

    const navLinks = document.querySelectorAll(
        ".navbar .nav-link"
    );

    function setActiveLink(link) {

        navLinks.forEach(function (item) {
            item.classList.remove("active");
            item.removeAttribute("aria-current");
        });

        link.classList.add("active");
        link.setAttribute("aria-current", "page");
    }

    navLinks.forEach(function (link) {

        link.addEventListener("click", function () {

            setActiveLink(this);

            // Close mobile navbar after clicking
            const navbar = document.querySelector("#mainNavbar");

            if (
                navbar &&
                navbar.classList.contains("show") &&
                typeof bootstrap !== "undefined"
            ) {
                bootstrap.Collapse
                    .getOrCreateInstance(navbar)
                    .hide();
            }

        });

    });


    // --------------------------------------
    // 2. ACTIVE LINK ON SCROLL
    // --------------------------------------

    const sections = document.querySelectorAll(
        ".hero-section, #about, #features, #how-it-works, #marketplace"
    );

    if ("IntersectionObserver" in window) {

        const observer = new IntersectionObserver(

            function (entries) {

                entries.forEach(function (entry) {

                    if (entry.isIntersecting) {

                        const sectionId = entry.target.id;

                        const activeLink = document.querySelector(
                            sectionId
                                ? '.navbar .nav-link[href="#' + sectionId + '"]'
                                : '.navbar .nav-link[href="#"]'
                        );

                        if (activeLink) {
                            setActiveLink(activeLink);
                        }

                    }

                });

            },

            {
                root: null,
                rootMargin: "-25% 0px -65% 0px",
                threshold: 0
            }

        );

        sections.forEach(function (section) {
            observer.observe(section);
        });

    }


    // --------------------------------------
    // 3. MARKETPLACE BUTTON
    // --------------------------------------

    const marketplaceButton = document.querySelector(
        ".marketplace-section .btn"
    );

    if (marketplaceButton) {

        marketplaceButton.addEventListener("click", function () {

            console.log("Opening EcoWaste Marketplace");

        });

    }


    // --------------------------------------
    // 4. FOOTER COPYRIGHT YEAR
    // --------------------------------------

    const copyright = document.querySelector(".copyright");

    if (copyright) {

        copyright.innerHTML =
            "© " + new Date().getFullYear() +
            " EcoWaste. All Rights Reserved.";

    }


    // --------------------------------------
    // 5. IMAGE LOADING
    // --------------------------------------

    const images = document.querySelectorAll("img");

    images.forEach(function (image) {

        image.addEventListener("error", function () {

            console.warn(
                "Image could not be loaded:",
                image.src
            );

        });

    });


});

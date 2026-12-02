import { useState, useEffect, useRef, useCallback } from "react";
import { driver, Driver } from "driver.js";
import "driver.js/dist/driver.css";
import "./tour.css";
import { TOUR_STEPS, getStepsForStage, deriveEnvStepId, deriveStudioStepId, TourStep } from "./tourConfig";
import { getTourState, saveTourState, resetTourState } from "./tourStorage";

/**
 * Helper to wait for an element in the DOM using polling & MutationObserver
 */
function waitForElement(selector: string, timeoutMs: number = 4000): Promise<HTMLElement | null> {
  return new Promise((resolve) => {
    const existing = document.querySelector<HTMLElement>(selector);
    if (existing) {
      return resolve(existing);
    }

    let observer: MutationObserver | null = null;
    const timeout = setTimeout(() => {
      if (observer) observer.disconnect();
      resolve(document.querySelector<HTMLElement>(selector));
    }, timeoutMs);

    observer = new MutationObserver(() => {
      const el = document.querySelector<HTMLElement>(selector);
      if (el) {
        clearTimeout(timeout);
        if (observer) observer.disconnect();
        resolve(el);
      }
    });

    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
    });
  });
}

/**
 * Helper to wait until no global operation loading backdrop is active in DOM
 */
function waitForBackdropDismissal(timeoutMs: number = 20000): Promise<void> {
  return new Promise((resolve) => {
    if (!document.querySelector(".global-loading-backdrop")) {
      return resolve();
    }

    let observer: MutationObserver | null = null;
    const timeout = setTimeout(() => {
      if (observer) observer.disconnect();
      resolve();
    }, timeoutMs);

    observer = new MutationObserver(() => {
      if (!document.querySelector(".global-loading-backdrop")) {
        clearTimeout(timeout);
        if (observer) observer.disconnect();
        resolve();
      }
    });

    observer.observe(document.body, {
      childList: true,
      subtree: true,
    });
  });
}

/**
 * Hook to manage stage-aware onboarding tour lifecycle with driver.js
 */
export function useOnboardingTour(currentStage: string, stageContext: Record<string, any> = {}) {
  const [welcomeModalOpen, setWelcomeModalOpen] = useState(false);
  const [tourActive, setTourActive] = useState(false);
  const [tourEnabled, setTourEnabled] = useState<boolean>(() => {
    try {
      return localStorage.getItem("mf_tour_enabled") === "true";
    } catch {
      return false;
    }
  });
  const isTourAllowed = Boolean(stageContext.isDemoAccount || tourEnabled);
  const isTourAllowedRef = useRef(isTourAllowed);
  isTourAllowedRef.current = isTourAllowed;
  const driverInstanceRef = useRef<Driver | null>(null);
  const currentStepRef = useRef<TourStep | null>(null);
  const stageRef = useRef(currentStage);
  const contextRef = useRef(stageContext);
  const isWaitingForActionRef = useRef(false);

  stageRef.current = currentStage;
  contextRef.current = stageContext;

  // Cleanup active driver on unmount
  useEffect(() => {
    return () => {
      if (driverInstanceRef.current) {
        driverInstanceRef.current.destroy();
      }
    };
  }, []);

  const dismissSpotlight = useCallback(() => {
    if (driverInstanceRef.current) {
      driverInstanceRef.current.destroy();
      driverInstanceRef.current = null;
    }
  }, []);

  // Format the popover HTML with steps, dots, title, description, buttons
  const buildPopoverHtml = useCallback((stepConfig: TourStep) => {
    const { title, description } = stepConfig.popover;
    const { stepNumber, totalSteps } = stepConfig;

    const dotsHtml = Array.from({ length: totalSteps })
      .map((_, i) => {
        const dotNum = i + 1;
        let className = "mf-tour-dot";
        if (dotNum === stepNumber) className += " active";
        else if (dotNum < stepNumber) className += " passed";
        return `<span class="${className}"></span>`;
      })
      .join("");

    const isFirstStep = stepNumber === 1 || Boolean(stepConfig.disableBack);
    const isLastStep = stepNumber === totalSteps;
    const isActionStep = stepConfig.actionType === "click";

    return `
      <div class="mf-tour-badge-row">
        <span class="mf-tour-badge">Step ${stepNumber} of ${totalSteps}</span>
        <div class="mf-tour-dots">${dotsHtml}</div>
      </div>
      <h4 class="driver-popover-title">${title}</h4>
      <div class="driver-popover-description">${description}</div>
      <div class="driver-popover-footer">
        <button type="button" class="mf-tour-skip-link" data-tour-action="skip">Skip tour</button>
        <div class="mf-tour-actions">
          ${
            !isFirstStep && !isActionStep
              ? `<button type="button" class="mf-tour-btn-back" data-tour-action="back">Back</button>`
              : ""
          }
          ${
            !isActionStep
              ? `<button type="button" class="mf-tour-btn-next" data-tour-action="next">
                  ${isLastStep ? "Finish" : stepConfig.nextBtnText || "Next"}
                </button>`
              : `<span class="mf-tour-action-hint">${stepConfig.actionHint || "Click the highlighted button to proceed"}</span>`
          }
        </div>
      </div>
    `;
  }, []);

  /**
   * Highlight a specific step by config
   */
  const highlightStep = useCallback(
    async (stepConfig: TourStep) => {
      if (!stepConfig) return;

      const state = getTourState();
      if (state.skipped) return;

      currentStepRef.current = stepConfig;

      // Check step condition if provided
      if (stepConfig.condition && !stepConfig.condition(contextRef.current)) {
        console.log(`[Tour] Condition not met for step ${stepConfig.id}; waiting for condition/action.`);
        return;
      }

      // If an operation overlay or loading backdrop is active, wait for it to dismiss before highlighting!
      if (document.querySelector(".global-loading-backdrop")) {
        console.log(`[Tour] Operation overlay active; waiting for it to finish before highlighting ${stepConfig.id}...`);
        dismissSpotlight();
        await waitForBackdropDismissal(20000);
        await new Promise((res) => setTimeout(res, 250));
      }

      // Wait for element to exist in DOM (for centered modals, target is not required)
      let targetEl: Element | null = null;
      if (!stepConfig.isCenteredModal) {
        targetEl = await waitForElement(stepConfig.element, 5000);
        if (!targetEl) {
          console.warn(`[Tour] Element ${stepConfig.element} not found, skipping gracefully.`);
          return;
        }
      }

      if (document.querySelector(".global-loading-backdrop")) {
        await waitForBackdropDismissal(20000);
        await new Promise((res) => setTimeout(res, 250));
      }

      // Smooth scroll into view if required or off-screen (skip for centered modals)
      if (!stepConfig.isCenteredModal && (stepConfig.scrollIntoView || stepConfig.id === "step-4-test-results") && targetEl) {
        targetEl.scrollIntoView({ behavior: "smooth", block: "center" });
        await new Promise((res) => setTimeout(res, 350));
      }

      // Destroy any prior active driver instance
      dismissSpotlight();

      const driverObj = driver({
        animate: true,
        smoothScroll: !stepConfig.isCenteredModal,
        allowClose: true,
        overlayColor: stepConfig.isCenteredModal ? "rgba(15, 23, 42, 0.82)" : "rgba(15, 23, 42, 0.65)",
        stagePadding: stepConfig.isCenteredModal ? 0 : 8,
        stageRadius: stepConfig.isCenteredModal ? 0 : 8,
        popoverClass: stepConfig.isCenteredModal
          ? "mf-tour-popover mf-tour-popover-centered"
          : "mf-tour-popover",
        onDestroyStarted: () => {
          driverObj.destroy();
        },
      });

      driverInstanceRef.current = driverObj;

      if (stepConfig.isCenteredModal) {
        driverObj.highlight({
          popover: {
            side: "bottom",
            align: "center",
            description: buildPopoverHtml(stepConfig),
          },
        });
      } else {
        driverObj.highlight({
          element: targetEl!,
          popover: {
            side: stepConfig.popover.side || "bottom",
            align: stepConfig.popover.align || "start",
            description: buildPopoverHtml(stepConfig),
          },
        });
      }

      // If target element is disconnected from DOM while highlighted, immediately destroy tour popover.
      // If an operation overlay appears while highlighted, dismiss spotlight and wait to re-highlight!
      const disconnectObserver = new MutationObserver(() => {
        if (!stepConfig.isCenteredModal && targetEl && !targetEl.isConnected) {
          dismissSpotlight();
          disconnectObserver.disconnect();
        } else if (document.querySelector(".global-loading-backdrop")) {
          dismissSpotlight();
          disconnectObserver.disconnect();
          waitForBackdropDismissal(20000).then(() => {
            setTimeout(() => {
              if (currentStepRef.current && !document.querySelector(".global-loading-backdrop")) {
                highlightStep(currentStepRef.current);
              }
            }, 300);
          });
        }
      });
      disconnectObserver.observe(document.body, { childList: true, subtree: true });

      // Add gentle pulse class and target click listener if not a centered modal
      if (!stepConfig.isCenteredModal && targetEl) {
        if (stepConfig.actionType === "click") {
          targetEl.classList.add("tour-pulse");
          isWaitingForActionRef.current = true;
        } else {
          isWaitingForActionRef.current = false;
        }

        // When the user clicks the highlighted button/modal, dismiss the popover immediately
        // Do NOT advance yet! Advance strictly when the process completes and emits an event.
        const handleTargetClick = () => {
          dismissSpotlight();
          targetEl.classList.remove("tour-pulse");
          targetEl.removeEventListener("click", handleTargetClick);
        };
        targetEl.addEventListener("click", handleTargetClick, { once: true });
      } else {
        isWaitingForActionRef.current = false;
      }

      // Wire up custom buttons in popover
      setTimeout(() => {
        const popoverEl = document.querySelector<HTMLElement>(".mf-tour-popover");
        if (!popoverEl) return;

        const skipBtn = popoverEl.querySelector<HTMLElement>('[data-tour-action="skip"]');
        const backBtn = popoverEl.querySelector<HTMLElement>('[data-tour-action="back"]');
        const nextBtn = popoverEl.querySelector<HTMLElement>('[data-tour-action="next"]');

        if (skipBtn) {
          skipBtn.onclick = (e) => {
            e.stopPropagation();
            skipTour();
          };
        }

        if (backBtn) {
          backBtn.onclick = (e) => {
            e.stopPropagation();
            goToPreviousStep(stepConfig);
          };
        }

        if (nextBtn) {
          nextBtn.onclick = (e) => {
            e.stopPropagation();
            goToNextStep(stepConfig);
          };
        }
      }, 50);
    },
    [buildPopoverHtml, dismissSpotlight]
  );

  const goToNextStep = useCallback(
    (currentStep: TourStep) => {
      // If it is an action step, user MUST complete the action to proceed
      if (currentStep.actionType === "click") {
        return;
      }

      dismissSpotlight();
      const stageSteps = getStepsForStage(currentStep.stage);
      const curIndex = stageSteps.findIndex((s) => s.id === currentStep.id);
      if (curIndex !== -1 && curIndex + 1 < stageSteps.length) {
        const nextStep = stageSteps[curIndex + 1];
        saveTourState({ currentStepIndex: curIndex + 1, currentStage: nextStep.stage });
        highlightStep(nextStep);
      } else {
        // Look in global sequence
        const globalIdx = TOUR_STEPS.findIndex((s) => s.id === currentStep.id) + 1;
        if (globalIdx < TOUR_STEPS.length) {
          const nextGlobalStep = TOUR_STEPS[globalIdx];
          saveTourState({ currentStepIndex: globalIdx, currentStage: nextGlobalStep.stage });
          if (nextGlobalStep.stage === stageRef.current) {
            highlightStep(nextGlobalStep);
          }
        } else {
          saveTourState({ completed: true, hasSeenTour: true });
          setTourActive(false);
        }
      }
    },
    [highlightStep, dismissSpotlight]
  );

  const goToPreviousStep = useCallback(
    (currentStep: TourStep) => {
      if (currentStep.disableBack || currentStep.actionType === "click") return;
      dismissSpotlight();
      const stageSteps = getStepsForStage(currentStep.stage);
      const curIndex = stageSteps.findIndex((s) => s.id === currentStep.id);
      if (curIndex > 0) {
        const prevStep = stageSteps[curIndex - 1];
        highlightStep(prevStep);
      }
    },
    [highlightStep, dismissSpotlight]
  );

  const skipTour = useCallback(() => {
    dismissSpotlight();
    saveTourState({ skipped: true, hasSeenTour: true });
    setTourActive(false);
    setWelcomeModalOpen(false);
  }, [dismissSpotlight]);

  const startTour = useCallback(
    (stageToStart = currentStage) => {
      try {
        localStorage.setItem("mf_tour_enabled", "true");
      } catch {}
      setTourEnabled(true);
      isTourAllowedRef.current = true;
      setWelcomeModalOpen(false);
      setTourActive(true);
      saveTourState({ hasSeenTour: true, skipped: false, completed: false });

      if (stageToStart === "Environment Setup") {
        const derivedId = deriveEnvStepId(
          contextRef.current.environmentConfig,
          contextRef.current.environmentPlan,
          contextRef.current.showDatabricksPrereqModal
        );
        const step = TOUR_STEPS.find((s) => s.id === derivedId);
        if (step) {
          highlightStep(step);
          return;
        }
      }

      if (stageToStart === "Sources") {
        const hasSources = Boolean(
          (contextRef.current.sourcesCount && contextRef.current.sourcesCount > 0) ||
          contextRef.current.isDemoAccount
        );
        const step = !hasSources
          ? TOUR_STEPS.find((s) => s.id === "step-3-add-source")
          : TOUR_STEPS.find((s) => s.id === "step-3-connector-agent") ||
            TOUR_STEPS.find((s) => s.id === "step-4-test-connection");
        if (step) {
          highlightStep(step);
          return;
        }
      }

      if (stageToStart === "Migration Workflow") {
        const derivedId = deriveStudioStepId(
          contextRef.current.promptSpec,
          contextRef.current.isDevAlreadyPassed,
          contextRef.current.hasInteractedPrompt,
          contextRef.current.hasAppliedDefaults
        );
        const step = TOUR_STEPS.find((s) => s.id === derivedId);
        if (step) {
          highlightStep(step);
          return;
        }
      }

      // Find first step for the stage
      const stageSteps = getStepsForStage(stageToStart, contextRef.current);
      if (stageSteps.length > 0) {
        highlightStep(stageSteps[0]);
      } else if (TOUR_STEPS.length > 0) {
        const eligible = TOUR_STEPS.filter((s) => !s.condition || s.condition(contextRef.current));
        highlightStep(eligible[0] || TOUR_STEPS[0]);
      }
    },
    [currentStage, highlightStep]
  );

  const restartTour = useCallback(() => {
    resetTourState();
    startTour(stageRef.current);
  }, [startTour]);

  const enableTour = useCallback(() => {
    try {
      localStorage.setItem("mf_tour_enabled", "true");
    } catch {}
    setTourEnabled(true);
    isTourAllowedRef.current = true;
    resetTourState();
    startTour(stageRef.current);
  }, [startTour]);

  const disableTour = useCallback(() => {
    try {
      localStorage.setItem("mf_tour_enabled", "false");
    } catch {}
    setTourEnabled(false);
    isTourAllowedRef.current = false;
    skipTour();
  }, [skipTour]);

  const toggleTour = useCallback(() => {
    if (tourEnabled) {
      disableTour();
    } else {
      enableTour();
    }
  }, [tourEnabled, enableTour, disableTour]);

  // Action-driven event notification: ONLY advance when the action has completed!
  const notify = useCallback(
    (event: string, payload: any = {}) => {
      if (!isTourAllowedRef.current) return;
      console.log(`[Tour] Event received: ${event}`, payload);

      // 1. Projects stage: Project created or selected successfully
      if (event === "project-created" || event === "project-selected") {
        setTimeout(() => {
          const step2 = TOUR_STEPS.find((s) => s.id === "step-2-proceed-sources");
          if (step2) {
            saveTourState({ currentStepIndex: 1, currentStage: "Projects" });
            highlightStep(step2);
          }
        }, 400);
        return;
      }

      // 1b. Environment Setup stage (Stage 2) action progression
      if (event === "env:prereq-selected" || event === "env:prereq-dismissed") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-save-config");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      if (event === "env:prereq-opened") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-choose-prereq");
          if (step) highlightStep(step);
        }, 300);
        return;
      }

      if (event === "env:config-saved") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-test-connection");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      if (event === "env:connection-tested") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-create-plan");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      if (event === "env:plan-created") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-run-preflight");
          if (step) highlightStep(step);
        }, 500);
        return;
      }

      if (event === "env:preflight-completed") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-approve-plan");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      if (event === "env:plan-approved") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-provision-dev");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      if (event === "env:provision-completed") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "env-proceed-sources");
          if (step) highlightStep(step);
        }, 400);
        return;
      }

      // 2a. Sources stage: Source created -> guide to Connector Agent
      if (event === "source-created") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "step-3-connector-agent");
          if (step) {
            saveTourState({ currentStepIndex: 3, currentStage: "Sources" });
            highlightStep(step);
          }
        }, 450);
        return;
      }

      if (event === "connector-agent-opened") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "connector-generate-token");
          if (step) highlightStep(step);
        }, 300);
        return;
      }

      if (event === "connector:token-generated") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "connector-download-env");
          if (step) highlightStep(step);
        }, 250);
        return;
      }

      if (event === "connector:env-downloaded") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "connector-download-exe");
          if (step) highlightStep(step);
        }, 150);
        return;
      }

      if (event === "connector:exe-downloaded") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "connector-close-modal");
          if (step) highlightStep(step);
        }, 250);
        return;
      }

      // 2b. Sources stage: Connector Agent modal closed -> guide to launch agent first
      if (event === "connector-agent-closed") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const guideStep = TOUR_STEPS.find((s) => s.id === "connector-launch-agent-guide");
          if (guideStep) {
            highlightStep(guideStep);
            return;
          }
          const testStep = TOUR_STEPS.find((s) => s.id === "step-4-test-connection") || TOUR_STEPS.find((s) => s.id === "step-3-test-connection");
          if (testStep) {
            highlightStep(testStep);
          }
        }, 400);
        return;
      }

      // 2b. Sources stage: Connection test completed
      if (event === "test-connection-completed") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const stepProceed = TOUR_STEPS.find((s) => s.id === "step-6-proceed-discovery");
          if (stepProceed) {
            saveTourState({ currentStepIndex: 5, currentStage: "Sources" });
            highlightStep(stepProceed);
          }
        }, 400);
        return;
      }

      // 3. Discovery stage: Discovery completed
      if (event === "discovery-completed") {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const stepTableSelect =
            TOUR_STEPS.find((s) => s.id === "step-discovery-table-selection") ||
            TOUR_STEPS.find((s) => s.id === "step-8-proceed-studio") ||
            TOUR_STEPS.find((s) => s.id === "step-7-proceed-studio");
          if (stepTableSelect) {
            saveTourState({ currentStepIndex: 8, currentStage: "Discovery" });
            highlightStep(stepTableSelect);
          }
        }, 400);
        return;
      }

      // 4. Studio stage: Sequential highlights
      if (event === "studio:prompt-entered") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "studio-parse-prompt");
          if (step) highlightStep(step);
        }, 300);
        return;
      }

      if (event === "studio:prompt-parsed") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const pSpec = payload?.promptSpec || contextRef.current.promptSpec;
          const derivedId = deriveStudioStepId(
            pSpec,
            Boolean(payload?.isDevAlreadyPassed || contextRef.current.isDevAlreadyPassed),
            true,
            false
          );
          const nextStep = TOUR_STEPS.find((s) => s.id === derivedId);
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      if (event === "studio:defaults-applied") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const step = TOUR_STEPS.find((s) => s.id === "studio-clarifications-save");
          if (step) highlightStep(step);
        }, 300);
        return;
      }

      if (event === "studio:clarifications-saved") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const derivedId = deriveStudioStepId(
            payload?.promptSpec || contextRef.current.promptSpec,
            Boolean(payload?.isDevAlreadyPassed || contextRef.current.isDevAlreadyPassed),
            true,
            true
          );
          const nextStep = TOUR_STEPS.find((s) => s.id === derivedId);
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      if (event === "studio:plan-approved") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const nextStep = TOUR_STEPS.find((s) => s.id === "studio-generate-artifacts");
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      if (event === "studio:artifacts-generated") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const nextStep = TOUR_STEPS.find((s) => s.id === "studio-review-artifacts");
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 500);
        return;
      }

      if (event === "studio:artifacts-validated") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const nextStep = TOUR_STEPS.find((s) => s.id === "studio-approve-artifacts");
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      if (event === "studio:artifacts-approved") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const nextStep = TOUR_STEPS.find((s) => s.id === "studio-deploy-dev");
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      if (event === "studio:reset-demo") {
        dismissSpotlight();
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const enterPromptStep = TOUR_STEPS.find((s) => s.id === "studio-enter-prompt");
          if (enterPromptStep) highlightStep(enterPromptStep);
        }, 400);
        return;
      }

      if (event.startsWith("studio:")) {
        setTimeout(async () => {
          await waitForBackdropDismissal();
          const derivedId = deriveStudioStepId(
            payload?.promptSpec || contextRef.current.promptSpec,
            Boolean(payload?.isDevAlreadyPassed || contextRef.current.isDevAlreadyPassed),
            contextRef.current.hasInteractedPrompt,
            contextRef.current.hasAppliedDefaults
          );
          const nextStep = TOUR_STEPS.find((s) => s.id === derivedId);
          if (nextStep) {
            highlightStep(nextStep);
          }
        }, 400);
        return;
      }

      // 5. Deployments stage: Modal opened & promotion confirmed
      if (event === "deploy:modal-opened") {
        setTimeout(() => {
          const confirmStep = TOUR_STEPS.find((s) => s.id === "deploy-confirm-promotion");
          if (confirmStep) highlightStep(confirmStep);
        }, 400);
        return;
      }

      if (event === "deploy:promotion-confirmed") {
        dismissSpotlight();
        saveTourState({ completed: true, hasSeenTour: true });
        setTourActive(false);
        return;
      }
    },
    [highlightStep, dismissSpotlight]
  );

  // Auto-start ONLY for demo account (or if production user explicitly enabled tour)
  useEffect(() => {
    if (!isTourAllowed) {
      dismissSpotlight();
      setWelcomeModalOpen(false);
      setTourActive(false);
      return;
    }
    const state = getTourState();
    if (!state.hasSeenTour && !state.skipped && !state.completed) {
      const timer = setTimeout(() => {
        setWelcomeModalOpen(true);
      }, 600);
      return () => clearTimeout(timer);
    }
  }, [isTourAllowed, dismissSpotlight]);

  // Listen for local connector dialog open & close events
  useEffect(() => {
    const handleConnectorOpened = () => {
      notify("connector-agent-opened");
    };
    const handleConnectorClosed = () => {
      notify("connector-agent-closed");
    };
    window.addEventListener("connector-agent-opened", handleConnectorOpened);
    window.addEventListener("connector-agent-closed", handleConnectorClosed);
    return () => {
      window.removeEventListener("connector-agent-opened", handleConnectorOpened);
      window.removeEventListener("connector-agent-closed", handleConnectorClosed);
    };
  }, [notify]);

  useEffect(() => {
    const handleConnectorTourEvent = (event: Event) => {
      const tourEvent = (event as CustomEvent<{ event?: string }>).detail?.event;
      if (tourEvent) notify(tourEvent);
    };
    window.addEventListener("connector-tour-event", handleConnectorTourEvent);
    return () => {
      window.removeEventListener("connector-tour-event", handleConnectorTourEvent);
    };
  }, [notify]);

  // When stage changes or state updates, resume tour seamlessly if allowed and not explicitly skipped
  useEffect(() => {
    if (!isTourAllowed) return;
    const state = getTourState();
    if (state.skipped) return;

    if (currentStage === "Projects") {
      // Only show step 2 if projects already exist and selected, otherwise step 1
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        if (stageContext.hasProject) {
          const step2 = TOUR_STEPS.find((s) => s.id === "step-2-proceed-sources");
          if (step2) highlightStep(step2);
        } else if (stageContext.isDemoAccount) {
          const demoStep = TOUR_STEPS.find((s) => s.id === "step-1-demo-project");
          if (demoStep) highlightStep(demoStep);
        } else {
          const step1 = TOUR_STEPS.find((s) => s.id === "step-1-new-project");
          if (step1) highlightStep(step1);
        }
      }, 500);
      return () => clearTimeout(timer);
    } else if (currentStage === "Environment Setup") {
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        const derivedId = deriveEnvStepId(
          stageContext.environmentConfig,
          stageContext.environmentPlan,
          stageContext.showDatabricksPrereqModal
        );
        const step = TOUR_STEPS.find((s) => s.id === derivedId);
        if (step) highlightStep(step);
      }, 500);
      return () => clearTimeout(timer);
    } else if (currentStage === "Sources") {
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        const connectorDialog = document.querySelector<HTMLDialogElement>("dialog[open]");
        if (connectorDialog) {
          const envBtn = connectorDialog.querySelector('[data-tour="download-agent-env-btn"]');
          const exeBtn = connectorDialog.querySelector('[data-tour="download-agent-exe-btn"]');
          const tokenBtn = connectorDialog.querySelector('[data-tour="generate-connector-token-btn"]');
          if (tokenBtn && !envBtn) {
            const step = TOUR_STEPS.find((s) => s.id === "connector-generate-token");
            if (step) { highlightStep(step); return; }
          } else if (envBtn && !exeBtn) {
            const step = TOUR_STEPS.find((s) => s.id === "connector-download-env");
            if (step) { highlightStep(step); return; }
          }
        }

        const hasSources = Boolean(
          (stageContext.sourcesCount && stageContext.sourcesCount > 0) ||
          stageContext.isDemoAccount
        );
        const step = !hasSources
          ? TOUR_STEPS.find((s) => s.id === "step-3-add-source")
          : TOUR_STEPS.find((s) => s.id === "step-3-connector-agent") ||
            TOUR_STEPS.find((s) => s.id === "step-4-test-connection") ||
            TOUR_STEPS.find((s) => s.id === "step-3-test-connection");
        if (step) highlightStep(step);
      }, 500);
      return () => clearTimeout(timer);
    } else if (currentStage === "Discovery") {
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        const isDiscovered = Boolean(stageContext.hasDiscovered || stageContext.isDiscoveryComplete);
        const step = isDiscovered
          ? TOUR_STEPS.find((s) => s.id === "step-discovery-table-selection") ||
            TOUR_STEPS.find((s) => s.id === "step-8-proceed-studio")
          : TOUR_STEPS.find((s) => s.id === "step-7-run-discovery") ||
            TOUR_STEPS.find((s) => s.id === "step-6-run-discovery");
        if (step) highlightStep(step);
      }, 500);
      return () => clearTimeout(timer);
    } else if (currentStage === "Migration Workflow") {
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        const derivedId = deriveStudioStepId(
          stageContext.promptSpec,
          stageContext.isDevAlreadyPassed,
          stageContext.hasInteractedPrompt,
          stageContext.hasAppliedDefaults
        );
        const step = TOUR_STEPS.find((s) => s.id === derivedId);
        if (step) highlightStep(step);
      }, 500);
      return () => clearTimeout(timer);
    } else if (currentStage === "Deployments") {
      const timer = setTimeout(async () => {
        await waitForBackdropDismissal();
        const step = TOUR_STEPS.find((s) => s.id === "deploy-authorize-promotion");
        if (step) highlightStep(step);
      }, 500);
      return () => clearTimeout(timer);
    }
  }, [
    currentStage,
    highlightStep,
    stageContext.promptSpec,
    stageContext.isDevAlreadyPassed,
    stageContext.hasProject,
    stageContext.environmentConfig,
    stageContext.environmentPlan,
    stageContext.isDemoAccount,
    isTourAllowed,
    stageContext.hasInteractedPrompt,
    stageContext.hasAppliedDefaults,
  ]);

  return {
    tourActive,
    tourEnabled: isTourAllowed,
    welcomeModalOpen,
    startTour,
    skipTour,
    restartTour,
    enableTour,
    disableTour,
    toggleTour,
    notify,
    highlightStep,
    dismissSpotlight,
  };
}

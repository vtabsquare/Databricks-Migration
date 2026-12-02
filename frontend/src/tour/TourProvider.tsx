import React, { createContext, useContext, ReactNode } from "react";
import { useOnboardingTour } from "./useOnboardingTour";
import { WelcomeModal } from "./WelcomeModal";

interface TourContextValue {
  tourEnabled: boolean;
  notify: (event: string, payload?: any) => void;
  restartTour: () => void;
  startTour: (stage?: string) => void;
  skipTour: () => void;
  enableTour: () => void;
  disableTour: () => void;
  toggleTour: () => void;
  dismissSpotlight: () => void;
}

const TourContext = createContext<TourContextValue>({
  tourEnabled: false,
  notify: () => {},
  restartTour: () => {},
  startTour: () => {},
  skipTour: () => {},
  enableTour: () => {},
  disableTour: () => {},
  toggleTour: () => {},
  dismissSpotlight: () => {},
});

interface TourProviderProps {
  children: ReactNode;
  currentStage: string;
  stageContext?: Record<string, any>;
}

export function TourProvider({ children, currentStage, stageContext = {} }: TourProviderProps) {
  const tour = useOnboardingTour(currentStage, stageContext);

  return (
    <TourContext.Provider
      value={{
        tourEnabled: tour.tourEnabled,
        notify: tour.notify,
        restartTour: tour.restartTour,
        startTour: tour.startTour,
        skipTour: tour.skipTour,
        enableTour: tour.enableTour,
        disableTour: tour.disableTour,
        toggleTour: tour.toggleTour,
        dismissSpotlight: tour.dismissSpotlight,
      }}
    >
      {children}
      <WelcomeModal
        isOpen={tour.welcomeModalOpen}
        onStart={() => tour.startTour()}
        onSkip={() => tour.skipTour()}
      />
    </TourContext.Provider>
  );
}

export function useTour(): TourContextValue {
  return useContext(TourContext);
}

import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { RootState } from "@/store";

interface UiConfigState {
  sidebarOpen: boolean;
  runPhasesVisible: boolean;
}

const initialState: UiConfigState = {
  sidebarOpen: true,
  runPhasesVisible: true,
};

const uiConfigSlice = createSlice({
  name: "uiConfig",
  initialState,
  reducers: {
    setSidebarOpen: (state, action: PayloadAction<boolean>) => {
      state.sidebarOpen = action.payload;
    },
    toggleSidebar: (state) => {
      state.sidebarOpen = !state.sidebarOpen;
    },
    toggleRunPhases: (state) => {
      state.runPhasesVisible = !state.runPhasesVisible;
    },
  },
});

export const { setSidebarOpen, toggleSidebar, toggleRunPhases } =
  uiConfigSlice.actions;

export const selectSidebarOpen = (state: RootState) =>
  state.uiConfig.sidebarOpen;

export const selectRunPhasesVisible = (state: RootState) =>
  state.uiConfig.runPhasesVisible;

export default uiConfigSlice.reducer;

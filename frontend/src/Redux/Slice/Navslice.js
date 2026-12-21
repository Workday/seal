
import { createSlice } from '@reduxjs/toolkit';

const initialState = {
  activeItems: ['/', '/ground-truth', '/eval-studio', '/report', '/evaluation', '/monitoring', '/models', '/reports', '/admin'],
};

const navSlice = createSlice({
  name: 'nav',
  initialState,
  reducers: {
    addActiveItem: (state, action) => {
      if (!state.activeItems.includes(action.payload)) {
        state.activeItems.push(action.payload);
      }
    },
    resetActiveItem: (state, action) => {
      state.activeItems = state.activeItems.filter(item => item !== action.payload);
    }
  },
});

export const { addActiveItem, resetActiveItem} = navSlice.actions;

export default navSlice.reducer;

/* The file drop target moved to `components/convert/Dropzone.tsx` when the converter became one
   panel for this page and the account page. This file keeps the old address for the two
   upload panels of this page (`./AudioUploadPanel.tsx`), which still import it from here. */
export { Dropzone, type DropzoneProps } from '@/components/convert/Dropzone';

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogMedia,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { type Model, useUninstallModelMutation } from "@/api/api.generated";
import { toast } from "@/lib/toast";
import { handleApiError } from "@/lib/apiUtils";
import { Trash2 } from "lucide-react";

type UninstallModelDialogProps = {
  model: Model | null;
  onOpenChange: (open: boolean) => void;
};

export const UninstallModelDialog = ({
  model,
  onOpenChange,
}: UninstallModelDialogProps) => {
  const [uninstallModel, { isLoading }] = useUninstallModelMutation();

  const handleConfirm = async () => {
    if (!model) return;

    try {
      await uninstallModel({
        modelName: encodeURIComponent(model.name),
      }).unwrap();
      toast.success(`Model "${model.display_name}" uninstalled`);
      onOpenChange(false);
    } catch (error) {
      handleApiError(error, "Failed to uninstall model");
    }
  };

  return (
    <AlertDialog open={model !== null} onOpenChange={onOpenChange}>
      <AlertDialogContent className="top-[20%] translate-y-0">
        <AlertDialogHeader>
          <AlertDialogMedia>
            <Trash2 className="text-destructive" />
          </AlertDialogMedia>
          <AlertDialogTitle>Uninstall Model?</AlertDialogTitle>
          <AlertDialogDescription>
            <p>
              Are you sure you want to uninstall <b>{model?.display_name}</b>?
              Its uploaded files will be deleted.
            </p>
            <p>This action cannot be undone!</p>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            onClick={handleConfirm}
            disabled={isLoading}
          >
            {isLoading ? "Uninstalling..." : "Uninstall"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
};

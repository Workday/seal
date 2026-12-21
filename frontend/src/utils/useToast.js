import { useCallback } from "react";
import Swal from "sweetalert2";

const useToast = () => {
    const showToast = useCallback((type = "success", message = "Action completed") => {
        Swal.fire({
            toast: true,
            position: "top-end",
            icon: type,
            title: message,
            showConfirmButton: false,
            timer: 3000,
            timerProgressBar: true,
        });
    }, []);

    return showToast;
};

export default useToast;
